# /// script
# requires-python = ">=3.12"
# ///
"""Google Chrome for Kuterlapa's model tools on Windows: the counterpart of
the macOS tools' chrome.js, with the same commands and answers.

    chrome.py tabs                       windows and their tabs; * marks the
                                         active tab
    chrome.py tab <target>               bring that tab, its window and
                                         Chrome to the front
    chrome.py close [targets] [yes]      close the tab the user sees, or the
                                         given tabs ("1.5 1.7"); others than
                                         the one in front need "yes"
    chrome.py open <url> [profile] [new|tab]
                                         open the address in a new tab of the
                                         front window, or only list the
                                         site's tabs when it is open already;
                                         with a profile name, in a window of
                                         that profile; "new": in a new
                                         window; "tab": a new tab in any case
    chrome.py read <target> [chars]      the page's title, address and text
    chrome.py fields <target>            its fields, buttons and links,
                                         numbered
    chrome.py fill <target> <n> <text> [submit]
    chrome.py click <target> <n>
    chrome.py actions <target>           the site pack's actions for the page
    chrome.py do <target> <action> [json]

A target is "window.tab" from `tabs`, for example "2.3"; an empty target
is the active tab of the front window, the one the user sees.

Windows has no AppleScript, so the tools reach Chrome through Kuterlapa's
extension (chrome/extension) and its native host (chrome/host.py): each
Chrome profile runs one, and the tools ask all of them. Windows are in
the order they last had the focus, the front one first.
"""

import ctypes
import json
import os
import re
import socket
import subprocess
import sys
import time
import winreg
from ctypes import wintypes
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOME = Path.home()
STATE = Path(os.environ.get("XDG_STATE_HOME") or HOME / ".local" / "state") / "kuterlapa"
CONFIG = Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config") / "kuterlapa"
CHROME_DATA = Path(os.environ.get("LOCALAPPDATA", HOME / "AppData" / "Local")) / "Google" / "Chrome" / "User Data"
EXTENSION = (Path(os.environ.get("XDG_DATA_HOME") or HOME / ".local" / "share") / "kuterlapa" / "tools" / "chrome" / "extension")

NO_EXTENSION = (
    "error: Chrome runs, but Kuterlapa's Chrome extension does not answer. The user installs it once in each Chrome "
    "profile: chrome://extensions, turn on Developer mode, Load unpacked, choose the folder "
    f"{EXTENSION}; then, in the extension's Details, turn on Allow user scripts. "
    "Until then chrome_open, chrome_history, chrome_bookmarks and chrome_profiles work, and the computer_* tools."
)

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.EnumWindows.argtypes = [ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM), wintypes.LPARAM]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.BringWindowToTop.argtypes = [wintypes.HWND]
user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
# Screen pixels, as Kuterlapa's shell and Chrome's window bounds use them.
user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))


class Fail(Exception):
    pass


# --- Windows --------------------------------------------------------------

def process_name(hwnd) -> str:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    handle = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buffer = ctypes.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return ""
        return Path(buffer.value).stem
    finally:
        kernel32.CloseHandle(handle)


def front() -> tuple[str, bool]:
    """The application in front: its name, and whether it is Chrome."""
    hwnd = user32.GetForegroundWindow()
    name = process_name(hwnd) if hwnd else ""
    return (name or "?"), name.lower() == "chrome"


def window_title(hwnd) -> str:
    buffer = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buffer, 512)
    return buffer.value


def chrome_windows() -> list[int]:
    """Chrome's visible top-level windows, closest to the front first."""
    found = []
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def each(hwnd, _):
        name = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(hwnd, name, 64)
        if name.value == "Chrome_WidgetWin_1" and user32.IsWindowVisible(hwnd) and window_title(hwnd) \
                and process_name(hwnd).lower() == "chrome":
            found.append(hwnd)
        return True

    user32.EnumWindows(callback(each), 0)
    return found


def chrome_running() -> bool:
    return bool(chrome_windows())


def hwnd_of(window: dict) -> int | None:
    """The Windows window that shows a Chrome window: Windows names it after
    the active tab, and its place matches Chrome's bounds."""
    title = next((t["title"] for t in window["tabs"] if t["active"]), "")
    best, best_score = None, 0
    for hwnd in chrome_windows():
        score = 0
        if title and window_title(hwnd).startswith(title):
            score += 2
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        if all(window.get(k) is not None for k in ("left", "top", "width", "height")) and \
                abs(rect.left - window["left"]) <= 16 and abs(rect.top - window["top"]) <= 16 and \
                abs((rect.right - rect.left) - window["width"]) <= 32:
            score += 1
        if score > best_score:
            best, best_score = hwnd, score
    return best


def bring_to_front(hwnd) -> bool:
    """Windows lets only the program in front choose the next one, so this
    joins the input of the window in front for a moment."""
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)
    foreground = user32.GetForegroundWindow()
    front_thread = user32.GetWindowThreadProcessId(foreground, None)
    own = kernel32.GetCurrentThreadId()
    attached = front_thread != own and user32.AttachThreadInput(own, front_thread, True)
    user32.BringWindowToTop(hwnd)
    user32.SetForegroundWindow(hwnd)
    if attached:
        user32.AttachThreadInput(own, front_thread, False)
    for _ in range(10):
        if user32.GetForegroundWindow() == hwnd:
            return True
        time.sleep(0.05)
    return False


def app(request: str) -> str:
    """A request to Kuterlapa's shell (shell.sock: a port and a token)."""
    try:
        port, token = (STATE / "shell.sock").read_text(encoding="utf-8").split()
        with socket.create_connection(("127.0.0.1", int(port)), timeout=10) as conn:
            conn.sendall(f"{token}\n{request}\n".encode())
            data = b""
            while chunk := conn.recv(4096):
                data += chunk
        return data.decode("utf-8").strip()
    except (OSError, ValueError) as error:
        return f"no answer from Kuterlapa ({error})"


# --- The extension --------------------------------------------------------

def hosts() -> list[Path]:
    folder = STATE / "chrome"
    return sorted(folder.glob("*.sock")) if folder.is_dir() else []


def request(host: Path, message: dict, timeout: float = 35) -> dict:
    port, token = host.read_text(encoding="utf-8").split()
    with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout) as conn:
        conn.sendall(f"{token}\n{json.dumps(message)}\n".encode("utf-8"))
        data = b""
        while chunk := conn.recv(65536):
            data += chunk
    return json.loads(data.decode("utf-8"))


def call(host: Path, message: dict):
    """The extension's answer, or Fail with its error."""
    try:
        answer = request(host, message)
    except (OSError, ValueError) as error:
        raise Fail(f"error: no answer from Chrome's extension ({error})")
    if "error" in answer:
        raise Fail(f"error: {answer['error']}")
    return answer.get("result")


def windows() -> list[dict]:
    """Chrome's windows of every profile, the one in front first; each
    with its host."""
    found = []
    for host in hosts():
        try:
            answer = request(host, {"command": "windows"}, timeout=10)
        except (OSError, ValueError):
            # A host that Chrome ended without its file going away.
            host.unlink(missing_ok=True)
            continue
        for w in answer.get("result") or []:
            found.append({**w, "host": host})
    if not found:
        if not chrome_running():
            raise Fail("Chrome is not running.")
        raise Fail(NO_EXTENSION)
    found.sort(key=lambda w: (not w["focused"], -w["focusedAt"]))
    return found


def parse_target(target: str | None) -> tuple[int, int]:
    text = (target or "").strip()
    if not text or text in ("0", "0.0"):
        return 0, 0
    m = re.fullmatch(r"(\d+)\.(\d+)", text)
    if not m:
        raise Fail(f'error: bad target "{text}": give window.tab from chrome_tabs, for example 2.3, or leave it out for the front tab')
    return int(m.group(1)), int(m.group(2))


def window_at(ws: list[dict], number: int) -> dict:
    if not ws:
        raise Fail("error: Chrome has no windows")
    if number > len(ws):
        raise Fail(f"error: no window {number}; see chrome_tabs")
    return ws[number - 1 if number > 0 else 0]


def active(window: dict) -> tuple[int, dict]:
    for i, t in enumerate(window["tabs"], 1):
        if t["active"]:
            return i, t
    return 1, window["tabs"][0]


def tab_at(ws: list[dict], target: str | None) -> tuple[dict, dict]:
    wn, tn = parse_target(target)
    w = window_at(ws, wn)
    if tn > len(w["tabs"]):
        raise Fail(f"error: no tab {wn}.{tn}; see chrome_tabs")
    return w, (w["tabs"][tn - 1] if tn > 0 else active(w)[1])


def in_page(window: dict, tab: dict, name: str, *args):
    return call(window["host"], {"command": "page", "tabId": tab["id"], "name": name, "args": list(args)})


def element_number(text: str) -> int:
    try:
        return int(str(text).strip())
    except ValueError:
        raise Fail(f'error: "{text}" is not an element number; give the number from chrome_fields')


def text_of(answer) -> str:
    return answer if isinstance(answer, str) else json.dumps(answer)


def show(window: dict, tab: dict) -> bool:
    """The tab, its window and Chrome in front, on whatever desktop."""
    call(window["host"], {"command": "activate", "windowId": window["id"], "tabId": tab["id"]})
    time.sleep(0.3)
    window = {**window, "tabs": [{**t, "active": t["id"] == tab["id"]} for t in window["tabs"]]}
    hwnd = hwnd_of(window)
    return bool(hwnd) and bring_to_front(hwnd)


def sees(ws: list[dict], window: dict, tab: dict) -> bool:
    """Whether the user sees this tab: Chrome in front, and the tab active
    in its front window."""
    return front()[1] and ws[0] is window and active(window)[1]["id"] == tab["id"]


# --- Site packs (tools/macos/chrome.js describes them) -----------------

def packs() -> list[dict]:
    by_folder = {}
    for root in (HERE / "sites", CONFIG / "sites"):
        if not root.is_dir():
            continue
        for folder in sorted(p for p in root.iterdir() if p.is_dir()):
            site = folder / "site.json"
            if not site.is_file():
                continue
            try:
                by_folder[folder.name] = {**json.loads(site.read_text(encoding="utf-8")), "dir": folder}
            except ValueError as error:
                by_folder[folder.name] = {"name": folder.name, "match": [], "broken": f"{site}: {error}"}
    return list(by_folder.values())


def pack_for(url: str) -> dict | None:
    m = re.match(r"^[a-z]+://([^/?#]+)([^?#]*)", url or "", re.I)
    if not m:
        return None
    host, path = m.group(1).lower(), m.group(2) or "/"
    for pack in packs():
        for entry in pack.get("match") or []:
            h, *rest = entry.lower().split("/")
            prefix = "/" + "/".join(rest) if rest else ""
            if (host == h or host.endswith("." + h)) and path.startswith(prefix):
                return pack
    return None


def site_note(url: str) -> str:
    pack = pack_for(url)
    if not pack or not pack.get("actions"):
        return ""
    return f"Site actions ({pack['name']}): {', '.join(pack['actions'])}. See chrome_actions; prefer them to clicking and searching."


def page_script(pack: dict, file: str, action: str, args: dict, result=None) -> str:
    parts = []
    for name in [*(pack.get("include") or []), file]:
        path = (pack["dir"] / name)
        if not path.is_file():
            raise Fail(f"error: site pack {pack['name']}: no file {name}")
        parts.append(path.read_text(encoding="utf-8"))
    body = parts.pop()
    return f"""(() => {{
const action = {json.dumps(action)};
const args = {json.dumps(args)};
const result = {json.dumps(result)};
{chr(10).join(parts)}
const out = (() => {{
{body}
}})();
return typeof out === "string" ? out : JSON.stringify(out);
}})()"""


def answer_of(text: str) -> dict:
    if text.startswith("{"):
        try:
            return json.loads(text)
        except ValueError:
            pass
    return {"text": text}


def run_script(window: dict, tab: dict, code: str) -> str:
    return text_of(call(window["host"], {"command": "script", "tabId": tab["id"], "code": code}))


def real_click(ws: list[dict], window: dict, tab: dict, point: dict) -> str:
    """A click of the real mouse at a point of the screen, through
    Kuterlapa: some pages (WhatsApp) ignore mouse events made in the page.
    Only on the tab the user sees, which comes to the front first."""
    if not (ws[0] is window and active(window)[1]["id"] == tab["id"]):
        return "error: this action clicks, so it works only on the tab the user sees; switch to it with chrome_tab"
    show(window, tab)
    # The page gives the point in the units of window.screenX; Windows
    # scales them with the display.
    scale = float(in_page(window, tab, "scale") or 1)
    answer = app(f"click-points {round(point['x'] * scale)} {round(point['y'] * scale)}")
    return "ok" if answer == "ok" else f"error: the click did not happen: {answer}"


# --- Profiles -------------------------------------------------------------

def profiles() -> dict[str, str]:
    """A profile's name, as Chrome shows it → its folder."""
    try:
        state = json.loads((CHROME_DATA / "Local State").read_text(encoding="utf-8"))
        return {info.get("name", d): d for d, info in state["profile"]["info_cache"].items()}
    except (OSError, KeyError, ValueError):
        return {"Default": "Default"}


def chrome_exe() -> str:
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, r"Software\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe") as key:
                return winreg.QueryValue(key, None)
        except OSError:
            continue
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.environ.get("LOCALAPPDATA")):
        path = Path(base or "") / "Google" / "Chrome" / "Application" / "chrome.exe"
        if path.is_file():
            return str(path)
    raise Fail("error: Chrome is not installed")


def host_of(url: str) -> str:
    m = re.match(r"^[a-z]+://(?:www\.)?([^/?#]+)", url or "", re.I)
    return m.group(1).lower() if m else ""


# --- Commands -------------------------------------------------------------

def tabs() -> str:
    ws = windows()
    out = []
    w = ws[0]
    n, t = active(w)
    tab = f"[1.{n}] {t['title'][:80]}"
    name, is_chrome = front()
    out.append(f"The user sees: {tab}" if is_chrome else
               f"Chrome is not in front: the user sees {name}. Chrome's front window shows {tab}; chrome_tab brings it to the user.")
    note = site_note(t["url"])
    if note:
        out.append(note)
    for i, w in enumerate(ws, 1):
        title = active(w)[1]["title"]
        private = " (incognito)" if w.get("incognito") else ""
        out.append(f'Window {i}: "{title}"{private} ({len(w["tabs"])} tabs)')
        for j, t in enumerate(w["tabs"], 1):
            mark = "*" if t["active"] else " "
            out.append(f"{mark} [{i}.{j}] {t['title'][:80]} | {t['url'][:100]}")
    return "\n".join(out)


def tab(args: list[str]) -> str:
    target = f"{args[0]}.{args[1]}" if len(args) > 1 and args[1] else (args[0] if args else "")
    if not target.strip():
        return "error: give the tab as window.tab from chrome_tabs"
    ws = windows()
    wn, tn = parse_target(target)
    w = window_at(ws, wn)
    if tn < 1 or tn > len(w["tabs"]):
        return f"error: no tab {target}; see chrome_tabs"
    t = w["tabs"][tn - 1]
    shown = show(w, t)
    note = site_note(t["url"])
    where = "now in front" if shown else "active in its window, but Windows did not bring Chrome to the front"
    return f"Tab {target}: {t['title']}, {where}.{chr(10) + note if note else ''}"


def close(args: list[str]) -> str:
    listed = (args[0] if args else "").strip()
    sure = args[1] if len(args) > 1 else ""
    name, is_chrome = front()
    if not listed and not is_chrome:
        return (f'error: Chrome is not in front: the user sees {name}, so "this tab" is probably not a Chrome tab. '
                "Give Chrome tabs by number only when the user meant Chrome.")
    ws = windows()
    seen_n, seen_t = active(ws[0])
    wanted = [parse_target(x) for x in re.split(r"[\s,]+", listed)] if listed else [(1, seen_n)]
    others = [(w, t) for w, t in wanted if not (w == 1 and t == seen_n) and not (w == 0 and t == 0)]
    if others and sure != "yes":
        names = []
        for w, t in others:
            win = window_at(ws, w)
            names.append(f"{w}.{t} {win['tabs'][t - 1]['title'] if 1 <= t <= len(win['tabs']) else '(no such tab)'}")
        return (f"error: not the tab the user sees (1.{seen_n} {seen_t['title']}): {'; '.join(names)}. "
                '"This tab" means the one the user sees: call chrome_close without tabs. To close the others, ask the '
                'user first (ask_user), then call again with confirm = "yes".')
    closed = []
    for w, t in [(1, seen_n) if (w, t) == (0, 0) else (w, t) for w, t in wanted]:
        win = window_at(ws, w)
        if t < 1 or t > len(win["tabs"]):
            closed.append(f"{w}.{t}: no such tab")
            continue
        victim = win["tabs"][t - 1]
        call(win["host"], {"command": "close", "tabIds": [victim["id"]]})
        closed.append(f"{w}.{t} {victim['title']}")
    return "Closed:\n" + "\n".join(closed)


def open_url(args: list[str]) -> str:
    url = args[0] if args else ""
    profile = args[1] if len(args) > 1 else ""
    how = args[2] if len(args) > 2 else ""
    if not url.strip():
        return "error: give the address"
    if profile:
        all_ = profiles()
        folder = all_.get(profile) or next((d for n, d in all_.items() if n.lower() == profile.lower()), None)
        if not folder:
            return f'error: no profile "{profile}"; profiles: {", ".join(all_)}'
        extra = ["--new-window"] if how == "new" else []
        subprocess.Popen([chrome_exe(), f"--profile-directory={folder}", *extra, url])
        return f"Opened in profile {profile}."
    try:
        ws = windows()
    except Fail as error:
        if str(error) == "Chrome is not running." or str(error) == NO_EXTENSION:
            # Without the extension Chrome opens it in the profile used last.
            subprocess.Popen([chrome_exe(), *(["--new-window"] if how == "new" else []), url])
            return "Opened in the Chrome profile used last."
        raise
    # The site is open already: say so, and open nothing. The model decides:
    # go to one of those tabs (chrome_tab), or open another one on purpose
    # ("tab"); the user may well want two of a site.
    if how not in ("new", "tab"):
        wanted = host_of(url)
        found = [f"[{i}.{j}] {t['title'][:60]} | {t['url'][:80]}"
                 for i, w in enumerate(ws, 1) for j, t in enumerate(w["tabs"], 1)
                 if wanted and host_of(t["url"]) == wanted]
        if found:
            return (f"Nothing opened: the site is open already in {'this tab' if len(found) == 1 else 'these tabs'}:\n"
                    + "\n".join(found)
                    + '\nGo to one with chrome_tab, or call chrome_open again with "tab" to open another tab anyway.')
    w = ws[0]
    opened = call(w["host"], {"command": "open", "url": url, "windowId": None if how == "new" else w["id"]})
    time.sleep(0.5)
    ws = windows()
    window = next((x for x in ws if x["host"] == w["host"] and x["id"] == opened["windowId"]), None)
    if window:
        hwnd = hwnd_of(window)
        if hwnd:
            bring_to_front(hwnd)
    return "Opened, now in front. The other chrome_* tools work on it without a target."


def read(args: list[str]) -> str:
    ws = windows()
    w, t = tab_at(ws, args[0] if args else "")
    try:
        limit = min(int(args[1]) if len(args) > 1 and args[1] else 6000, 30000)
    except ValueError:
        limit = 6000
    text = text_of(in_page(w, t, "read", limit))
    note = site_note(t["url"])
    return f"{t['title']}\n{t['url']}{chr(10) + note if note else ''}\n\n{text}"


def fields(args: list[str]) -> str:
    ws = windows()
    w, t = tab_at(ws, args[0] if args else "")
    listed = in_page(w, t, "mark") or []
    return f"{t['title']}\n" + ("\n".join(listed) if listed else "No fields, buttons or links.")


def fill(args: list[str]) -> str:
    target, n, text, submit = (args + ["", "", "", ""])[:4]
    ws = windows()
    w, t = tab_at(ws, target)
    n = element_number(n)
    answer = text_of(in_page(w, t, "element", "fill", n, text))
    if answer != "ok":
        return answer
    if submit == "submit":
        # A real Enter, as the user would press it: a page such as Gmail
        # handles that itself, but a form sent from a script reloads the
        # whole page. Only on the tab the user sees.
        if sees(ws, w, t) and app("key Return") == "ok":
            return f"Filled {n} and pressed Enter."
        in_page(w, t, "enter")
        return f"Filled {n} and pressed Enter in the page (not the tab in front, so no real key)."
    # Read the field back a moment later: a page can change it again.
    time.sleep(0.4)
    shown = in_page(w, t, "element", "value", n, "")
    if isinstance(shown, str):
        return f"Filled {n}, but then: {shown}"
    # Pages often add spaces (a phone number in groups): compare without them.
    if re.sub(r"\s+", "", shown["value"]) != re.sub(r"\s+", "", text):
        return (f"error: field {n} ({json.dumps(shown['name'], ensure_ascii=False)}) shows "
                f"{json.dumps(shown['value'], ensure_ascii=False)}, not the text; the page did not take it or changed it")
    return (f"Filled {n} ({json.dumps(shown['name'], ensure_ascii=False)}): it shows "
            f"{json.dumps(shown['value'], ensure_ascii=False)}.")


def click(args: list[str]) -> str:
    ws = windows()
    w, t = tab_at(ws, args[0] if args else "")
    n = element_number(args[1] if len(args) > 1 else "")
    answer = text_of(in_page(w, t, "element", "click", n, ""))
    return f"Clicked {n} {answer[4:]}." if answer.startswith("ok") else answer


def actions(args: list[str]) -> str:
    ws = windows()
    _, t = tab_at(ws, args[0] if args else "")
    pack = pack_for(t["url"])
    if not pack:
        return f"No site pack for {t['url'][:80]}. Use chrome_read, chrome_fields, chrome_fill and chrome_click."
    if pack.get("broken"):
        return f"error: {pack['broken']}"
    out = [f"{pack['name']}{': ' + pack['hint'] if pack.get('hint') else ''}", "Actions, for chrome_do:"]
    for name, a in (pack.get("actions") or {}).items():
        params = a.get("params") or {}
        out.append(f"- {name}({', '.join(params)}): {a.get('description', '')}")
        for p, d in params.items():
            out.append(f"    {p}: {d}")
    return "\n".join(out)


def do(args: list[str]) -> str:
    target, name, given_json = (args + ["", "", ""])[:3]
    ws = windows()
    w, t = tab_at(ws, target)
    pack = pack_for(t["url"])
    if not pack:
        return "error: no site pack for this page; see chrome_actions"
    if pack.get("broken"):
        return f"error: {pack['broken']}"
    action = (pack.get("actions") or {}).get(name)
    if not action:
        return f'error: {pack["name"]} has no action "{name}"; it has {", ".join(pack.get("actions") or {})}'
    given = {}
    if given_json.strip():
        try:
            given = json.loads(given_json)
        except ValueError as error:
            return f'error: args must be a JSON object, for example {{"name": "Anna"}}: {error}'
    missing = [p for p in (action.get("params") or {}) if given.get(p) in (None, "")]
    if missing:
        return f"error: {name} needs {', '.join(missing)}"
    first = run_script(w, t, page_script(pack, action["script"], name, given))
    if first.startswith("error:"):
        return first
    answer = answer_of(first)
    # A script may ask to run again a moment later, with its answer as
    # `result`: after it typed a search, to read the results.
    for _ in range(4):
        if not answer.get("again"):
            break
        time.sleep(float(answer.get("wait") or 1))
        first = run_script(w, t, page_script(pack, action["script"], name, given, answer))
        if first.startswith("error:"):
            return first
        answer = answer_of(first)
    if answer.get("error"):
        return f"error: {answer['error']}"
    if answer.get("click"):
        done = real_click(ws, w, t, answer["click"])
        if done != "ok":
            return done
    if not action.get("check"):
        return answer.get("text", first)
    time.sleep(float(action.get("wait") or 1))
    checked = run_script(w, t, page_script(pack, action["check"], name, given, answer))
    if checked.startswith("error:"):
        return checked
    final = answer_of(checked)
    return f"error: {final['error']}" if final.get("error") else final.get("text", checked)


COMMANDS = {
    "tabs": lambda a: tabs(), "tab": tab, "close": close, "open": open_url, "read": read, "fields": fields,
    "fill": fill, "click": click, "actions": actions, "do": do,
}


def main(argv: list[str]) -> int:
    command, *args = argv or [""]
    handler = COMMANDS.get(command)
    if not handler:
        print(__doc__.strip())
        return 2
    try:
        print(handler(args))
    except Fail as error:
        print(str(error))
    return 0


if __name__ == "__main__":
    # Windows writes pipes in its code page; the core reads UTF-8.
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
