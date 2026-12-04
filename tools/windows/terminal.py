# /// script
# requires-python = ">=3.12"
# dependencies = ["comtypes"]
# ///
"""Windows Terminal for Kuterlapa's model tools, through UI Automation:
the macOS iTerm tools' counterpart (tools/macos/iterm.js).

    terminal.py tabs                          windows and tabs; * marks the
                                              active tab of each window
    terminal.py tab <target>                  switch to a tab and bring its
                                              window to the front
    terminal.py read [target] [lines]         the last lines of a tab
    terminal.py run [target] <command> [seconds] [anyway]
                                              type a command and Enter, and
                                              answer the output after it
    terminal.py new [command]                 a new tab, optionally running a
                                              command
    terminal.py close <target>                close a tab
    terminal.py interrupt [target]            Ctrl+C in a tab

A target is window.tab, as `tabs` numbers them; without one, the active
tab of the terminal window in front. Windows Terminal shows only the
active tab's text, and takes typed text only while its window is in
front: reading or typing into another tab switches to it first.

Typing goes through Kuterlapa's shell (key and type requests), like the
controller's keys.
"""

import ctypes
import os
import re
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

import comtypes.client

comtypes.client.GetModule("UIAutomationCore.dll")
from comtypes.gen.UIAutomationClient import (  # noqa: E402
    CUIAutomation,
    IUIAutomation,
    IUIAutomationSelectionItemPattern,
    IUIAutomationTextPattern,
)

CLASS_NAME, CONTROL_TYPE = 30012, 30003
TAB_ITEM = 50019
TEXT_PATTERN, SELECTION_ITEM_PATTERN = 10014, 10010
SUBTREE, CHILDREN = 4, 2
WINDOW_CLASS = "CASCADIA_HOSTING_WINDOW_CLASS"

# Claude Code's input box: text typed there is a message to that Claude.
CLAUDE_CODE = re.compile(r"⏵⏵|\? for shortcuts|esc to interrupt|shift\+tab to cycle")
# tmux's status line at the bottom: "[session] 0:bash* 1:vim-". tmux cuts
# the space at the end of status-left when the line is full.
TMUX_STATUS = re.compile(r"^\[([^\]]+)\]\s*\d+:")

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.EnumWindows.argtypes = [ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM), wintypes.LPARAM]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.BringWindowToTop.argtypes = [wintypes.HWND]
user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]


class Fail(Exception):
    pass


_uia = None


def uia():
    global _uia
    if _uia is None:
        _uia = comtypes.client.CreateObject(CUIAutomation._reg_clsid_, interface=IUIAutomation)
    return _uia


dwmapi = ctypes.WinDLL("dwmapi")
DWMWA_CLOAKED = 14


def elsewhere(hwnd) -> bool:
    """Whether a window is on another virtual desktop: Windows cloaks such
    windows."""
    value = ctypes.c_int()
    dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), DWMWA_CLOAKED, ctypes.byref(value), ctypes.sizeof(value))
    return value.value != 0


def window_handles() -> list[int]:
    """Terminal windows: those on the current virtual desktop first, each
    group with the one closest to the front first. The user keeps a
    terminal on each desktop, and means the one in sight."""
    found = []
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def each(hwnd, _):
        name = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(hwnd, name, 64)
        # Windows Terminal keeps a hidden window of its own: only visible
        # ones count, so that the numbers match what the user sees.
        if name.value == WINDOW_CLASS and user32.IsWindowVisible(hwnd):
            found.append(hwnd)
        return True

    user32.EnumWindows(callback(each), 0)
    return sorted(found, key=elsewhere)


def tabs_of(hwnd):
    element = uia().ElementFromHandle(hwnd)
    items = element.FindAll(SUBTREE, uia().CreatePropertyCondition(CONTROL_TYPE, TAB_ITEM))
    return element, [items.GetElement(i) for i in range(items.Length)]


def selected(tab) -> bool:
    pattern = tab.GetCurrentPattern(SELECTION_ITEM_PATTERN).QueryInterface(IUIAutomationSelectionItemPattern)
    return bool(pattern.CurrentIsSelected)


def text_of(hwnd) -> list[str]:
    """The active tab's text, without the empty lines at its end."""
    element = uia().ElementFromHandle(hwnd)
    term = element.FindFirst(SUBTREE, uia().CreatePropertyCondition(CLASS_NAME, "TermControl"))
    if not term:
        raise Fail("the terminal window shows no text")
    pattern = term.GetCurrentPattern(TEXT_PATTERN).QueryInterface(IUIAutomationTextPattern)
    lines = [line.rstrip() for line in pattern.DocumentRange.GetText(-1).splitlines()]
    while lines and not lines[-1].strip():
        lines.pop()
    return lines


def parse_target(target: str | None) -> tuple[int, int] | None:
    if not target or not target.strip():
        return None
    m = re.fullmatch(r"\s*(\d+)\.(\d+)\s*", target)
    if not m:
        raise Fail(f"bad tab {target!r}: give window.tab from terminal_tabs, such as 1.2")
    return int(m.group(1)), int(m.group(2))


def resolve(target: str | None, switch: bool):
    """The window and tab of a target, or the front window's active tab.
    With `switch`, a target becomes the active tab of its window."""
    handles = window_handles()
    if not handles:
        raise Fail("no Windows Terminal window is open")
    wanted = parse_target(target)
    if wanted is None:
        hwnd = handles[0]
        if elsewhere(hwnd):
            raise Fail("no Windows Terminal window on this virtual desktop; terminal_tabs lists those on the "
                       "others, and terminal_new_tab opens one here")
        _, tabs = tabs_of(hwnd)
        tab = next((t for t in tabs if selected(t)), tabs[0] if tabs else None)
        return hwnd, tab
    w, t = wanted
    if not 1 <= w <= len(handles):
        raise Fail(f"no window {w}; there are {len(handles)}")
    hwnd = handles[w - 1]
    if elsewhere(hwnd):
        # A window on another desktop shows UI Automation no tabs: bring
        # it to the front, which takes the user to its desktop, first.
        bring_to_front(hwnd)
        time.sleep(0.5)
    _, tabs = tabs_of(hwnd)
    if not 1 <= t <= len(tabs):
        raise Fail(f"no tab {w}.{t}; window {w} has {len(tabs)}")
    tab = tabs[t - 1]
    if switch and not selected(tab):
        tab.GetCurrentPattern(SELECTION_ITEM_PATTERN).QueryInterface(IUIAutomationSelectionItemPattern).Select()
        time.sleep(0.3)
    return hwnd, tab


def bring_to_front(hwnd):
    """Windows lets only the program in front choose the next one, so this
    joins the input of the window in front for a moment."""
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)
    front = user32.GetForegroundWindow()
    front_thread = user32.GetWindowThreadProcessId(front, None)
    own = ctypes.windll.kernel32.GetCurrentThreadId()
    attached = front_thread != own and user32.AttachThreadInput(own, front_thread, True)
    user32.BringWindowToTop(hwnd)
    user32.SetForegroundWindow(hwnd)
    if attached:
        user32.AttachThreadInput(own, front_thread, False)
    for _ in range(10):
        if user32.GetForegroundWindow() == hwnd:
            return
        time.sleep(0.05)
    raise Fail("Windows did not bring the terminal to the front; click it, then try again")


def shell(request: str) -> str:
    """A request to Kuterlapa's shell: on Windows the socket file holds a
    port and a token (docs/protocol.md)."""
    import socket

    state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "kuterlapa"
    port, token = (state / "shell.sock").read_text(encoding="utf-8").split()
    with socket.create_connection(("127.0.0.1", int(port)), timeout=10) as conn:
        conn.sendall(f"{token}\n{request}\n".encode())
        data = b""
        while chunk := conn.recv(4096):
            data += chunk
    answer = data.decode("utf-8").strip()
    if answer != "ok":
        raise Fail(f"Kuterlapa: {answer}")
    return answer


def not_a_shell(lines: list[str]) -> str:
    """Why a command must not be typed into this tab, or "": a model once
    typed a command into a tab where Claude Code ran inside tmux, and that
    Claude ran it. Windows Terminal does not say which program runs in a
    tab, so this reads the screen."""
    tail = "\n".join(lines[-6:])
    if CLAUDE_CODE.search(tail):
        return ("this tab shows Claude Code: typed text would be a message to it. Use claude_question and "
                "claude_answer for its questions, or terminal_new_tab for a shell.")
    if lines and TMUX_STATUS.match(lines[-1]):
        return ("this tab shows a tmux session, whatever runs in it. Use tmux_send or tmux_do for it, tmux_attach "
                "to show another session, or terminal_new_tab for a shell.")
    return ""


def tabs() -> str:
    out = []
    for w, hwnd in enumerate(window_handles(), 1):
        if elsewhere(hwnd):
            # UI Automation shows no tabs of a window on another desktop;
            # its title is the title of its active tab.
            title = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(hwnd, title, 512)
            out.append(f"* {w}.? {title.value} (another virtual desktop: its active tab; terminal_tab {w}.1 goes "
                       "there and shows its tabs)")
            continue
        _, items = tabs_of(hwnd)
        for t, tab in enumerate(items, 1):
            mark = "*" if selected(tab) else " "
            out.append(f"{mark} {w}.{t} {tab.CurrentName}")
    return "\n".join(out) if out else "No Windows Terminal window is open."


def read(target: str | None, count: int) -> str:
    hwnd, tab = resolve(target, switch=True)
    lines = text_of(hwnd)
    return "\n".join(lines[-count:]) if lines else "(the tab is empty)"


def run(target: str | None, command: str, seconds: float, anyway: bool) -> str:
    hwnd, tab = resolve(target, switch=True)
    before = text_of(hwnd)
    # "anyway" comes only from terminal_type_anyway, which the user
    # approves first.
    refuse = "" if anyway else not_a_shell(before)
    if refuse:
        return (f"error: not run: {refuse} If the user asked for exactly this, use terminal_type_anyway: "
                "it asks the user first.")
    bring_to_front(hwnd)
    shell(f"type {command}")
    shell("key Return")
    # Wait for output: until the text stops changing for a second, or the
    # time is up.
    limit = time.monotonic() + min(max(seconds, 1), 120)
    last, still = None, 0.0
    after = before
    while time.monotonic() < limit:
        time.sleep(0.3)
        after = text_of(hwnd)
        still = still + 0.3 if after == last else 0.0
        last = after
        if still >= 1.0 and after != before:
            break
    # The new part: from the last line that shows the command.
    start = len(after) - 1
    while start > 0 and command[:40] not in after[start]:
        start -= 1
    fresh = after[start:] if start > 0 else after[max(len(before) - 1, 0):]
    done = "" if time.monotonic() < limit else "\n(still running when the time was up; read the tab again later)"
    return "\n".join(fresh[-200:]) + done


def new(command: str) -> str:
    # The tab goes into the terminal window of this virtual desktop: it
    # comes to the front first, and "-w 0" means the window used last.
    # Without one here, a new window opens here. The command runs on
    # Windows; "wsl -e …" runs it in WSL.
    here = [h for h in window_handles() if not elsewhere(h)]
    if here:
        try:
            bring_to_front(here[0])
        except Fail:
            pass
    window = ["-w", "0"] if here else ["-w", "new"]
    args = ["wt.exe", *window, "new-tab"] + (["--", *command.split()] if command.strip() else [])
    subprocess.Popen(args, creationflags=subprocess.CREATE_NO_WINDOW)
    time.sleep(1.0)
    handles = window_handles()
    if handles:
        try:
            bring_to_front(handles[0])
        except Fail:
            pass
    return f"New tab, now in front{', ran: ' + command if command.strip() else ''}. terminal_read without a target reads it."


def close(target: str) -> str:
    if not (target or "").strip():
        return "error: name the tab to close as window.tab from terminal_tabs"
    hwnd, tab = resolve(target, switch=True)
    name = tab.CurrentName
    bring_to_front(hwnd)
    shell("key ctrl+shift+w")
    return f"Closed {target} {name}"


def interrupt(target: str | None) -> str:
    hwnd, tab = resolve(target, switch=True)
    bring_to_front(hwnd)
    shell("key ctrl+c")
    return f"Ctrl+C sent to {tab.CurrentName}"


def front_tab() -> tuple[str, list[str]]:
    """The active tab of the terminal window closest to the front: its
    title and text. tmux.py finds the tmux session it shows from this."""
    hwnd, tab = resolve(None, switch=False)
    return (tab.CurrentName if tab else ""), text_of(hwnd)


def tab_titles() -> list[tuple[str, str]]:
    """Each tab's target and title, for tmux.py's attach."""
    out = []
    for w, hwnd in enumerate(window_handles(), 1):
        _, items = tabs_of(hwnd)
        out += [(f"{w}.{t}", tab.CurrentName) for t, tab in enumerate(items, 1)]
    return out


def number(text: str | None, default: float) -> float:
    try:
        return float(text) if text and text.strip() else default
    except ValueError:
        return default


def main(argv: list[str]) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    command, *args = argv or [""]
    args += [""] * 4
    try:
        if command == "tabs":
            print(tabs())
        elif command == "tab":
            hwnd, tab = resolve(args[0], switch=True)
            bring_to_front(hwnd)
            print(f"Now in front: {tab.CurrentName}. The other terminal_* tools work on it without a target.")
        elif command == "read":
            print(read(args[0] or None, int(number(args[1], 40))))
        elif command == "run":
            print(run(args[0] or None, args[1], number(args[2], 10), args[3] == "anyway"))
        elif command == "new":
            print(new(" ".join(a for a in args if a)))
        elif command == "close":
            print(close(args[0]))
        elif command == "interrupt":
            print(interrupt(args[0] or None))
        else:
            print(__doc__.strip())
            return 2
        return 0
    except (Fail, OSError, comtypes.COMError) as e:
        print(f"error: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
