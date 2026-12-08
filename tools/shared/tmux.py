#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["comtypes; sys_platform == 'win32'"]
# ///
"""tmux and Claude Code for Kuterlapa's model tools, on this computer
("local") or on a host reached by SSH with a key.

The same file serves macOS and Windows. The terminal the user sees is
iTerm on macOS and Windows Terminal on Windows (terminal.py next to this
file). On Windows, "local" is tmux in WSL.

    tmux.py panes <host>                  the panes: target, program, title;
                                          Claude Code panes that wait for an
                                          answer are marked
    tmux.py read <host> <pane> [lines]    the last lines of a pane
    tmux.py send <host> <pane> <text>     type text into a pane and press
                                          Enter (a message to Claude Code)
    tmux.py question <host> <pane>        the question Claude Code waits on:
                                          its options, numbered
    tmux.py answer <host> <pane> <choice> answer it: "2", "1,3" for several,
                                          "submit" or "cancel" on the review
    tmux.py ask <host> <pane>             show Claude Code's questions in
                                          Kuterlapa's overlay, one by one;
                                          the user picks with the controller
    tmux.py ask-front                     the same for the Claude Code in
                                          the terminal's front tab (a controller
                                          button, without a model)
    tmux.py attach <host> <session>       open a tmux session in the terminal, so the
                                          user sees it: its tab if one shows
                                          it, else a new tab
    tmux.py place [host] [pane]           "front" when the user sees that pane
                                          (the terminal in front, its front
                                          tab showing it); otherwise the
                                          host, pane and its program. Without
                                          a host, the front tab's pane; on a
                                          host without a pane, its client
                                          used last (as "do" picks them)
    tmux.py do action=<a> [host=<h>] [pane=<p>] [target=<t>]
                                          change tmux: split, go to another
                                          pane or window, open a window;
                                          without a host, the session of
                                          the terminal's front tab

Claude Code (2.1) draws its questions like this: numbered options, a
number key picks one (or ticks it, when several may be picked), the
right arrow goes to the next question, and a review asks "Ready to submit
your answers?". A few menus have no numbers: arrows and Enter.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import socket
import subprocess
import sys
import time

STATE = os.path.join(os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "kuterlapa")
WINDOWS = sys.platform == "win32"
# The terminal the user sees, and what "local" is.
TERMINAL = "Windows Terminal" if WINDOWS else "iTerm"
HERE = "WSL" if WINDOWS else "this Mac"
LOCAL = ("", "local", "localhost")
FOOTERS = ("Esc to cancel", "Enter to select", "Enter to confirm")
RULE = re.compile(r"^\s*[─╌━-]{8,}\s*$")
NUMBERED = re.compile(r"^\s*(❯\s*)?(\d+)\.\s+(.*\S)\s*$")
BOX = re.compile(r"^\[(.)\]\s*(.*)$")


class Fail(Exception):
    pass


def tmux(host: str, *args: str, script: str | None = None) -> str:
    """Runs tmux here or on the host; or a shell script on the host."""
    if host in LOCAL:
        command = ["/bin/sh", "-c", script] if script else ["tmux", "-u", *args]
        if WINDOWS:
            command = ["wsl.exe", "-e", *command]
    else:
        remote = script if script else " ".join(shlex.quote(a) for a in ["tmux", "-u", *args])
        command = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", host, remote]
    # UTF-8 whatever the system's code page: panes show Polish letters and
    # Claude Code's signs.
    done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    if done.returncode != 0:
        raise Fail((done.stderr or done.stdout).strip() or f"tmux failed on {host}")
    return done.stdout


def screen(host: str, pane: str, lines: int = 80) -> list[str]:
    text = tmux(host, "capture-pane", "-p", "-J", "-t", pane, "-S", f"-{lines}")
    return [line.rstrip() for line in text.split("\n")]


def panes(host: str) -> str:
    # tmux may turn tabs in its output into "_": a printable separator.
    sep = " |~| "
    listing = tmux(host, "list-panes", "-a", "-F",
                   sep.join(["#{session_name}:#{window_index}.#{pane_index}", "#{pane_current_command}", "#{pane_title}"]))
    rows = [line.split(sep) for line in listing.splitlines() if line.count(sep) == 2]
    if not rows:
        return "No tmux panes."
    # Claude Code shows as "claude", or as its version number (2.1.319).
    claude = [r[0] for r in rows if r[1] == "claude" or re.fullmatch(r"\d+\.\d+\.\d+", r[1])]
    waiting = set()
    if claude:
        # One round trip: which of them wait for an answer.
        footer = "|".join(FOOTERS)
        script = "; ".join(
            f"tmux capture-pane -p -J -t {shlex.quote(t)} -S -40 | grep -v '^[[:space:]]*$' | tail -n 3 "
            f"| grep -qE '{footer}|Submit answers' && echo {shlex.quote(t)}"
            for t in claude) + "; true"
        waiting = set(tmux(host, script=script).split())
    # The pane the user sees: the one in the terminal's front tab, if that
    # tab shows this host's tmux.
    try:
        front_host, front_pane = front()
        seen = front_pane if same_host(front_host, host) else None
    except (Fail, OSError, subprocess.TimeoutExpired, ValueError):
        seen = None
    out = []
    for target, command, title in rows:
        kind = "Claude Code" if target in claude else command
        # Claude Code puts a status sign before its title ("✳", or "_" once
        # tmux has cleaned it).
        title = re.sub(r"^[_✳⠂⠐*·]\s+", "", title)
        mark = " | WAITS FOR AN ANSWER" if target in waiting else ""
        if target == seen:
            mark += f" | IN {TERMINAL.upper()}'S FRONT TAB"
        out.append(f"{target} | {kind} | {title}{mark}")
    return "\n".join(out)


def same_host(a: str, b: str) -> bool:
    return a == b or (a in LOCAL and b in LOCAL)


def question(lines: list[str]) -> dict | None:
    """The dialog at the bottom of a Claude Code screen, or None."""
    filled = [i for i, line in enumerate(lines) if line.strip()]
    if not filled:
        return None
    last = filled[-1]
    if any(f in lines[last] for f in FOOTERS):
        # The dialog ends with its footer, the last thing on the screen.
        end = last
    elif NUMBERED.match(lines[last]) and any(lines[i].lstrip().startswith("❯") and NUMBERED.match(lines[i]) for i in filled[-8:]):
        # The review of the answers has no footer: its options end it.
        end = last + 1
    else:
        return None
    # Up to the question tabs, Claude's own output (⏺ ⎿ ✻) or the user's
    # last message (a "❯ " line that is not a numbered option).
    def top(line: str) -> bool:
        t = line.lstrip()
        return t.startswith(("←", "⏺", "⎿", "✻")) or (line.startswith("❯ ") and not NUMBERED.match(line))
    start = end
    while start > 0 and not top(lines[start - 1]) and end - start < 60:
        start -= 1
    # The tabs of several questions belong to the dialog.
    if start > 0 and lines[start - 1].lstrip().startswith("←"):
        start -= 1
    block = lines[start:end]
    options, current = [], None
    for line in block:
        m = NUMBERED.match(line)
        if m:
            label = m.group(3)
            box = BOX.match(label)
            option = {"n": int(m.group(2)), "label": box.group(2) if box else label}
            if box:
                option["ticked"] = box.group(1) not in (" ", "")
            if m.group(1):
                current = option["n"]
            options.append(option)
        elif options and line.startswith("      ") and line.strip() and not RULE.match(line) and line.strip() != "Submit":
            # A description under an option.
            options[-1].setdefault("about", line.strip())
    # The options that count: from the last "1." on.
    ones = [i for i, o in enumerate(options) if o["n"] == 1]
    if ones:
        options = options[ones[-1]:]
    text = [l.strip() for l in block if l.strip() and not RULE.match(l) and not NUMBERED.match(l)]
    tabs_line = next((l.strip() for l in block if l.strip().startswith("←") and l.strip().endswith("→")), "")
    tabs = [t.strip() for t in re.split(r"\s{2,}", tabs_line.strip("←→ ")) if t.strip()] if tabs_line else []
    review = any("Ready to submit your answers?" in l for l in block)
    if options:
        kind = "review" if review else "several" if any("ticked" in o for o in options) else "one"
        if any("Do you want to" in l for l in block):
            kind = "permission"
        # The question: the text line just before the options.
        first = next(i for i, l in enumerate(block) if NUMBERED.match(l))
        before = [l.strip() for l in block[:first] if l.strip() and not RULE.match(l) and not l.strip().startswith("←")]
        ask = before[-1] if before else ""
        details = before[:-1]
        for o in options:
            low = o["label"].lower().rstrip(".")
            if low in ("type something", "chat about this"):
                o["special"] = "text" if low == "type something" else "chat"
        return {"kind": kind, "question": ask, "details": details, "tabs": tabs, "options": options, "current": current}
    # A menu without numbers: the marked line and its neighbours.
    marked = [i for i, l in enumerate(block) if l.lstrip().startswith("❯ ")]
    if not marked:
        return None
    m = marked[-1]
    lo = m
    while lo > 0 and block[lo - 1].strip() and block[lo - 1].startswith(" ") and len(block[lo - 1]) - len(block[lo - 1].lstrip()) <= 4 and not RULE.match(block[lo - 1]):
        lo -= 1
    hi = m
    while hi + 1 < len(block) and block[hi + 1].strip() and not RULE.match(block[hi + 1]):
        hi += 1
    items = [block[i].replace("❯", "").strip() for i in range(lo, hi + 1)]
    # The line before the menu that says what it asks.
    before = [l.strip() for l in block[:lo] if l.strip() and not RULE.match(l)]
    options = [{"n": i + 1, "label": item} for i, item in enumerate(items)]
    return {"kind": "menu", "question": before[-1] if before else "", "details": before[:-1][-3:], "tabs": [],
            "options": options, "current": m - lo + 1}


def describe(q: dict | None) -> str:
    if not q:
        return "No question waits in this pane."
    kinds = {
        "one": "a question, pick one", "several": "a question, pick any number",
        "permission": "a permission prompt", "review": "the review of the answers", "menu": "a menu without numbers",
    }
    lines = [f"Claude Code asks ({kinds[q['kind']]}): {q['question']}"]
    if q["tabs"]:
        lines.append("Questions: " + " · ".join(q["tabs"]))
    for d in q["details"][-6:]:
        lines.append(f"  {d}")
    for o in q["options"]:
        tick = "" if "ticked" not in o else ("[x] " if o["ticked"] else "[ ] ")
        about = f" ({o['about']})" if o.get("about") and o["about"] != o["label"] else ""
        special = {"text": " — then type your own text", "chat": " — leaves the question to talk"}.get(o.get("special"), "")
        lines.append(f"  {o['n']}. {tick}{o['label']}{about}{special}")
    return "\n".join(lines)


def keys(host: str, pane: str, *names: str):
    for name in names:
        tmux(host, "send-keys", "-t", pane, name)
        time.sleep(0.25)


def answer(host: str, pane: str, choice: str) -> str:
    q = question(screen(host, pane))
    if not q:
        raise Fail("No question waits in this pane.")
    choice = choice.strip().lower()
    numbers = {o["n"] for o in q["options"]}
    if q["kind"] == "review" and choice in ("submit", "cancel"):
        wanted = next((o["n"] for o in q["options"] if o["label"].lower().startswith(choice)), None)
        if wanted is None:
            raise Fail(f"No {choice} option in the review.")
        picks = [wanted]
    else:
        try:
            picks = [int(x) for x in re.split(r"[,\s]+", choice) if x]
        except ValueError:
            raise Fail(f"Not option numbers: {choice}")
        if not picks or any(p not in numbers for p in picks):
            raise Fail(f"No option {choice}. {describe(q)}")
    if q["kind"] == "several":
        # Tick exactly the chosen ones, then go on to the next question.
        for o in q["options"]:
            if "ticked" in o and o["ticked"] != (o["n"] in picks):
                keys(host, pane, str(o["n"]))
        keys(host, pane, "Right")
    elif len(picks) != 1:
        raise Fail("This question takes one option.")
    elif q["kind"] == "menu":
        step = picks[0] - (q["current"] or 1)
        keys(host, pane, *(["Down"] * step if step > 0 else ["Up"] * -step), "Enter")
    else:
        keys(host, pane, str(picks[0]))
    time.sleep(0.8)
    chosen = ", ".join(o["label"] for o in q["options"] if o["n"] in picks)
    after = question(screen(host, pane))
    return f"Answered: {chosen}.\n" + (describe(after) if after else "No question waits any more.")


def kuterlapa(line: str, wait: float) -> str:
    """One request to Kuterlapa's core (docs/protocol.md): a Unix socket, or
    on Windows a port and a token in the socket's file."""
    path = os.path.join(STATE, "core.sock")
    if WINDOWS:
        port, token = open(path, encoding="utf-8").read().split()
        s = socket.create_connection(("127.0.0.1", int(port)), timeout=wait)
        s.sendall(f"{token}\n".encode())
    else:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(wait)
        s.connect(path)
    with s:
        s.sendall((line.replace("\n", " ") + "\n").encode())
        data = b""
        while chunk := s.recv(4096):
            data += chunk
        return data.decode().strip()


def ask(host: str, pane: str) -> str:
    """Each question of the pane in the overlay, until none waits."""
    done = []
    for _ in range(12):
        q = question(screen(host, pane))
        if not q:
            break
        where = f"Claude Code · {host} {pane}"
        if q["kind"] == "review":
            # "● Which color?" and "→ Green" lines: "Which color? → Green".
            pairs, asked = [], None
            for d in q["details"]:
                if d.startswith("●"):
                    asked = d.lstrip("● ").strip()
                elif d.startswith("→") and asked:
                    pairs.append(f"{asked} → {d.lstrip('→ ').strip()}")
                    asked = None
            summary = "\n".join(pairs)
            request = {"kind": "question", "title": where, "tool": "", "command": summary,
                       "description": "Wysłać odpowiedzi do Claude Code?"}
            reply = kuterlapa("approve " + json.dumps(request), 150)
            done.append(answer(host, pane, "submit" if reply == "yes" else "cancel").split("\n")[0])
            continue
        shown = [o for o in q["options"] if not o.get("special")]
        labels = [o["label"] for o in shown]
        request = {"kind": "question", "title": where, "tool": "", "command": "\n".join(q["details"][-6:]),
                   "description": q["question"] or "Claude Code pyta", "options": labels,
                   "multiple": q["kind"] == "several"}
        if len(labels) > 6:
            return "\n".join(done + [f"Too many options for the overlay. {describe(q)}"])
        reply = kuterlapa("approve " + json.dumps(request), 150)
        if not reply.startswith("chose "):
            return "\n".join(done + ["The user cancelled; the question still waits in Claude Code."])
        # "chose 1,3: …": numbers in the overlay's list, which leaves out
        # the special options; back to Claude Code's numbers.
        picked = [i for i in reply[len("chose "):].split(":")[0].split(",") if i.strip()]
        numbers = [str(shown[int(i) - 1]["n"]) for i in picked]
        if q["kind"] == "several" and not numbers:
            for o in q["options"]:
                if o.get("ticked"):
                    keys(host, pane, str(o["n"]))
            keys(host, pane, "Right")
            done.append("Answered: none ticked.")
            continue
        done.append(answer(host, pane, ",".join(numbers)).split("\n")[0])
    return "\n".join(done) if done else "No question waits in this pane."


FRONT = """const it = Application("iTerm2");
const s = it.currentWindow().currentSession();
const v = (n) => { try { return s.variable({ named: n }) || ""; } catch (e) { return ""; } };
JSON.stringify({ name: s.name(), tty: s.tty(), commandLine: v("commandLine"), autoName: v("autoName") });"""

# ssh options that take a value: the host comes after them.
SSH_VALUES = set("bcDEeFIiJLlmOopQRSWw")


def ssh_host(words: list[str]) -> str | None:
    """The host of an "ssh [options] <host> [command]" command line."""
    if not words or os.path.basename(words[0]).lower() not in ("ssh", "ssh.exe"):
        return None
    rest = iter(words[1:])
    for word in rest:
        if word.startswith("-"):
            if len(word) == 2 and word[1] in SSH_VALUES:
                next(rest, None)
            continue
        return word
    return None


def front() -> tuple[str, str]:
    """The host and tmux pane behind the terminal's front tab."""
    return front_windows() if WINDOWS else front_iterm()


def front_iterm() -> tuple[str, str]:
    """The host and tmux pane behind iTerm's front tab: the host from the
    tab's "ssh <host>", the pane from the tmux client of that tab (its tty
    here; on a host, the session named in the tab's title, or else the
    client used last)."""
    done = subprocess.run(["osascript", "-l", "JavaScript", "-e", FRONT], capture_output=True, text=True, timeout=10)
    if done.returncode != 0:
        raise Fail("iTerm has no window in front.")
    info = json.loads(done.stdout)
    host = ssh_host((info.get("commandLine") or "").split()) or "local"
    sep = " |~| "
    listing = tmux(host, "list-clients", "-F", sep.join([
        "#{client_tty}", "#{session_name}:#{window_index}.#{pane_index}", "#{session_name}", "#{client_activity}"]))
    clients = [line.split(sep) for line in listing.splitlines() if line.count(sep) == 3]
    if not clients:
        raise Fail(f"No tmux client{' on ' + host if host != 'local' else ''} for iTerm's front tab.")
    if host == "local":
        mine = [c for c in clients if c[0] == info.get("tty")]
    else:
        title = (info.get("autoName") or info.get("name") or "").replace(" (ssh)", "").strip()
        mine = [c for c in clients if c[2] == title]
    chosen = max(mine or clients, key=lambda c: int(c[3] or 0))
    return host, chosen[1]


def terminal_module():
    """terminal.py, which sits next to this file once installed."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import terminal

    return terminal


def ssh_destinations() -> list[str]:
    """The hosts of the ssh connections open now, from WSL and from
    Windows: the front tab's tmux is on one of them, or in WSL itself."""
    hosts: list[str] = []
    listings = [
        ["wsl.exe", "-e", "ps", "-eo", "args"],
        ["powershell.exe", "-NoProfile", "-Command",
         "Get-CimInstance Win32_Process -Filter \"Name='ssh.exe'\" | ForEach-Object CommandLine"],
    ]
    for command in listings:
        try:
            done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired):
            continue
        for line in done.stdout.splitlines():
            # Windows quotes a program path with spaces ("C:\Program
            # Files\Git\usr\bin\ssh.exe"): keep it one word, without quotes.
            try:
                words = [w.strip('"') for w in shlex.split(line, posix=False)]
            except ValueError:
                words = line.split()
            host = ssh_host(words)
            if host and host not in hosts:
                hosts.append(host)
    return hosts


def front_windows() -> tuple[str, str]:
    """The host and tmux pane behind Windows Terminal's front tab. Windows
    Terminal does not say what runs in a tab, so the session's name comes
    from tmux's status line at the bottom of the tab ("[work] 0:bash*"),
    and the host is the one of WSL and the open ssh connections whose tmux
    has a client of that session, used last."""
    terminal = terminal_module()
    _title, lines = terminal.front_tab()
    status = next((m for m in (terminal.TMUX_STATUS.match(l) for l in reversed(lines[-3:])) if m), None)
    if not status:
        raise Fail("Windows Terminal's front tab shows no tmux session.")
    session = status.group(1)
    sep = " |~| "
    found: list[tuple[str, list[str]]] = []

    def clients(host: str):
        try:
            listing = tmux(host, "list-clients", "-F", sep.join([
                "#{session_name}:#{window_index}.#{pane_index}", "#{session_name}", "#{client_activity}"]))
        except (Fail, OSError, subprocess.TimeoutExpired):
            return
        for line in listing.splitlines():
            parts = line.split(sep)
            if len(parts) == 3 and parts[1] == session:
                found.append((host, parts))

    # All hosts at once: each is an ssh round trip.
    import threading

    workers = [threading.Thread(target=clients, args=(h,)) for h in ["local", *ssh_destinations()]]
    for w in workers:
        w.start()
    for w in workers:
        w.join()
    if not found:
        raise Fail(f"No tmux client of the session {session} in WSL or on the hosts of the open ssh connections.")
    host, parts = max(found, key=lambda f: int(f[1][2] or 0))
    return host, parts[0]


def note(text: str):
    """A short note in Kuterlapa's overlay."""
    try:
        kuterlapa(f"note {text}", 5)
    except OSError:
        pass


def ask_front() -> str:
    host, pane = front()
    where = pane if host == "local" else f"{pane} na {host}"
    if not question(screen(host, pane)):
        note(f"Claude Code w {where} na nic nie czeka.")
        return f"No question waits in {where}."
    result = ask(host, pane)
    if result.startswith("The user cancelled"):
        note("Anulowane: pytanie dalej czeka w Claude Code.")
    return result


# What tmux_do can do: the tmux command for each, on the pane ("{pane}")
# or its session ("{session}").
ACTIONS = {
    "split-side": ["split-window", "-h", "-t", "{pane}", "-c", "#{pane_current_path}"],
    "split-below": ["split-window", "-v", "-t", "{pane}", "-c", "#{pane_current_path}"],
    "pane-up": ["select-pane", "-U", "-t", "{pane}"],
    "pane-down": ["select-pane", "-D", "-t", "{pane}"],
    "pane-left": ["select-pane", "-L", "-t", "{pane}"],
    "pane-right": ["select-pane", "-R", "-t", "{pane}"],
    "zoom": ["resize-pane", "-Z", "-t", "{pane}"],
    "window-new": ["new-window", "-t", "{session}:", "-c", "#{pane_current_path}"],
    "window-next": ["next-window", "-t", "{session}"],
    "window-previous": ["previous-window", "-t", "{session}"],
    "window": ["select-window", "-t", "{session}:{target}"],
    "windows": [],
}


def where(host: str | None, pane: str | None) -> tuple[str, str]:
    """The host and pane to act on: as given, or the terminal's front tab; on a
    host without a pane, the pane of its client used last."""
    if not host:
        return front()
    if pane:
        return host, pane
    sep = " |~| "
    listing = tmux(host, "list-clients", "-F", sep.join(["#{session_name}:#{window_index}.#{pane_index}", "#{client_activity}"]))
    clients = [line.split(sep) for line in listing.splitlines() if line.count(sep) == 1]
    if not clients:
        raise Fail(f"No tmux client on {host}: give the pane.")
    return host, max(clients, key=lambda c: int(c[1] or 0))[0]


FRONT_APP = """ObjC.import("AppKit");
const app = $.NSWorkspace.sharedWorkspace.frontmostApplication;
app.isNil() ? "" : app.bundleIdentifier.js;"""


def terminal_in_front() -> bool:
    """Whether the terminal is the application in front. On Windows this is
    not checked yet: the front tab of Windows Terminal counts."""
    if WINDOWS:
        return True
    done = subprocess.run(["osascript", "-l", "JavaScript", "-e", FRONT_APP], capture_output=True, text=True, timeout=10)
    return done.stdout.strip() == "com.googlecode.iterm2"


def place(host: str | None, pane: str | None) -> str:
    """"front" when the user sees the pane that a tool with this host and
    pane acts on; otherwise where it is. Kuterlapa asks the user before a
    tool acts on a pane that is not in front."""
    host, pane = where(host or None, pane or None)
    sep = " |~| "
    command, title, canonical = pane, "", pane
    try:
        canonical, command, title = tmux(host, "display-message", "-p", "-t", pane, sep.join(
            ["#{session_name}:#{window_index}.#{pane_index}", "#{pane_current_command}", "#{pane_title}"])).strip().split(sep, 2)
    except (Fail, ValueError):
        pass
    try:
        front_host, front_pane = front()
        seen = same_host(front_host, host) and front_pane == canonical and terminal_in_front()
    except (Fail, OSError, subprocess.TimeoutExpired, ValueError):
        seen = False
    if seen:
        return "front"
    if command == "claude" or re.fullmatch(r"\d+\.\d+\.\d+", command):
        command = "Claude Code"
    title = re.sub(r"^[_✳⠂⠐*·]\s+", "", title)
    where_ = HERE if host in LOCAL else host
    return f"tmux on {where_}, pane {canonical} ({command}: {title})"


def do(action: str, host: str | None, pane: str | None, target: str | None) -> str:
    if action not in ACTIONS:
        raise Fail(f"No action {action}. Actions: {', '.join(ACTIONS)}")
    host, pane = where(host, pane)
    session = pane.split(":")[0]
    if action == "window" and not target:
        raise Fail("Give the window's number or name as target.")
    if action != "windows":
        args = [a.replace("{pane}", pane).replace("{session}", session).replace("{target}", target or "") for a in ACTIONS[action]]
        tmux(host, *args)
    sep = " |~| "
    windows = tmux(host, "list-windows", "-t", session, "-F",
                   sep.join(["#{window_index}", "#{window_name}", "#{window_panes}", "#{?window_active,*,}"]))
    lines = []
    for line in windows.splitlines():
        index, name, count, active = (line.split(sep) + ["", "", "", ""])[:4]
        lines.append(f"{'*' if active else ' '} window {index} {name} ({count} pane{'s' if count != '1' else ''})")
    now = tmux(host, "display-message", "-p", "-t", session, sep.join(["#{session_name}:#{window_index}.#{pane_index}", "#{pane_current_command}"]))
    current, command = (now.strip().split(sep) + [""])[:2]
    at = host if host != "local" else HERE
    return f"Done: {action} in {session} on {at}. Now in pane {current} ({command}).\n" + "\n".join(lines)


TABS = """const it = Application("iTerm2");
const out = [];
it.windows().forEach((w, i) => w.tabs().forEach((t, j) => {
  const s = t.currentSession();
  let command = "";
  try { command = s.variable({ named: "commandLine" }) || ""; } catch (e) {}
  out.push({ window: i + 1, tab: j + 1, name: s.name(), command });
}));
JSON.stringify(out);"""


def attach(host: str, session: str) -> str:
    """The session in the terminal: go to a tab that shows it, or open one."""
    tmux(host, "has-session", "-t", session)
    return attach_windows(host, session) if WINDOWS else attach_iterm(host, session)


def attach_windows(host: str, session: str) -> str:
    terminal = terminal_module()
    remote = host not in LOCAL
    # A tab named after the session (tmux names it so with set-titles on)
    # that still shows it: the title stays after tmux has quit, so the tab's
    # bottom line must be the session's status line.
    for target, title in terminal.tab_titles():
        if title.strip() != session:
            continue
        hwnd, _tab = terminal.resolve(target, switch=True)
        lines = terminal.text_of(hwnd)
        status = terminal.TMUX_STATUS.match(lines[-1]) if lines else None
        if status and status.group(1) == session:
            terminal.bring_to_front(hwnd)
            return f"Went to Windows Terminal tab {target}, which shows the tmux session {session}."
    # "-u": UTF-8 in any case (see attach_iterm).
    command = f"ssh -t {host} tmux -u attach -t {session}" if remote else f"wsl.exe -e tmux -u attach -t {session}"
    terminal.new(command)
    return f"Opened the tmux session {session}{' on ' + host if remote else ' in WSL'} in a new Windows Terminal tab ({command})."


def attach_iterm(host: str, session: str) -> str:
    """The session in iTerm: go to a tab that shows it, or open one."""
    here = os.path.dirname(os.path.abspath(__file__))
    iterm = ["osascript", "-l", "JavaScript", os.path.join(here, "iterm.js")]
    listing = subprocess.run(["osascript", "-l", "JavaScript", "-e", TABS], capture_output=True, text=True, timeout=15)
    tabs = json.loads(listing.stdout) if listing.returncode == 0 and listing.stdout.strip() else []
    remote = host not in LOCAL
    for t in tabs:
        # tmux names the tab after its session: "work (ssh)" or "work (tmux)".
        name = re.sub(r"\s*\((ssh|tmux)\)$", "", t["name"]).strip()
        words = t["command"].split()
        on_host = (words[:1] == ["ssh"] and host in words) if remote else not (words[:1] == ["ssh"])
        if name == session and on_host:
            subprocess.run(iterm + ["tab", str(t["window"]), str(t["tab"])], capture_output=True, text=True, timeout=15)
            return f"Went to iTerm tab {t['window']}.{t['tab']}, which shows the tmux session {session}."
    # "-u": UTF-8 in any case. "ssh host command" starts no login shell, so
    # the host sets no LANG, and tmux would show every non-ASCII letter
    # (ą, ę, ó; Claude Code's ❯) as "_".
    command = f"ssh -t {shlex.quote(host)} tmux -u attach -t {shlex.quote(session)}" if remote \
        else f"tmux -u attach -t {shlex.quote(session)}"
    done = subprocess.run(iterm + ["new", command], capture_output=True, text=True, timeout=15)
    if done.returncode != 0:
        raise Fail(f"iTerm did not open a tab: {(done.stderr or done.stdout).strip()}")
    return f"Opened the tmux session {session}{' on ' + host if remote else ''} in a new iTerm tab ({command})."


def send(host: str, pane: str, text: str) -> str:
    tmux(host, "send-keys", "-t", pane, "-l", "--", text)
    time.sleep(0.2)
    tmux(host, "send-keys", "-t", pane, "Enter")
    return f"Typed into {host} {pane} and pressed Enter."


def main(argv: list[str]) -> int:
    # Panes show Polish letters; Windows would write its code page.
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        if len(argv) >= 2 and argv[0] == "panes":
            print(panes(argv[1]))
        elif len(argv) >= 3 and argv[0] == "read":
            count = int(argv[3]) if len(argv) > 3 and argv[3] else 40
            print("\n".join(screen(argv[1], argv[2], max(count, 1))[-count:]).strip("\n"))
        elif len(argv) >= 4 and argv[0] == "send":
            print(send(argv[1], argv[2], argv[3]))
        elif len(argv) >= 3 and argv[0] == "question":
            print(describe(question(screen(argv[1], argv[2]))))
        elif len(argv) >= 4 and argv[0] == "answer":
            print(answer(argv[1], argv[2], argv[3]))
        elif len(argv) >= 3 and argv[0] == "ask":
            print(ask(argv[1], argv[2]))
        elif argv and argv[0] == "ask-front":
            print(ask_front())
        elif len(argv) >= 3 and argv[0] == "attach":
            print(attach(argv[1], argv[2]))
        elif argv and argv[0] == "place":
            print(place(argv[1] if len(argv) > 1 else None, argv[2] if len(argv) > 2 else None))
        elif argv and argv[0] == "do":
            named = dict(a.split("=", 1) for a in argv[1:] if "=" in a)
            print(do(named.get("action", ""), named.get("host") or None, named.get("pane") or None, named.get("target") or None))
        else:
            print(__doc__.strip())
            return 2
        return 0
    except (Fail, subprocess.TimeoutExpired, OSError) as e:
        print(f"error: {e}")
        if argv and argv[0] == "ask-front":
            note(f"Pytanie z terminala: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
