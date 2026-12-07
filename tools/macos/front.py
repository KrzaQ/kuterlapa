#!/usr/bin/env python3
"""What the user sees in the application in front, for Kuterlapa's model.

    front.py <bundle id>

The core runs this before each chat message and gives the model one line:
the application, and what it shows. It prints nothing for an application
it does not know; the core then gives the window's title. Only iTerm and
Chrome have more: the tab, and for iTerm the tmux session behind it.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

ITERM = """const it = Application("iTerm2");
const w = it.currentWindow();
const s = w.currentSession();
const v = (n) => { try { return s.variable({ named: n }) || ""; } catch (e) { return ""; } };
JSON.stringify({ name: s.name(), job: v("jobName"), commandLine: v("commandLine") });"""

CHROME = """const c = Application("Google Chrome");
const t = c.windows[0].activeTab();
JSON.stringify({ title: t.title(), url: t.url() });"""


def jxa(script: str) -> dict:
    done = subprocess.run(["osascript", "-l", "JavaScript", "-e", script],
                          capture_output=True, text=True, timeout=5)
    if done.returncode != 0:
        raise RuntimeError(done.stderr.strip())
    return json.loads(done.stdout)


def iterm() -> str:
    tab = jxa(ITERM)
    line = f"iTerm, tab \"{tab['name']}\""
    try:
        import tmux
        host, pane = tmux.front()
    except Exception:
        return line
    where = "this Mac" if host in tmux.LOCAL else host
    sep = " |~| "
    try:
        command, title = tmux.tmux(host, "display-message", "-p", "-t", pane,
                                   f"#{{pane_current_command}}{sep}#{{pane_title}}").strip().split(sep, 1)
    except Exception:
        return f"{line}: tmux on {where}, pane {pane}"
    if command == "claude" or re.fullmatch(r"\d+\.\d+\.\d+", command):
        command = "Claude Code"
    title = re.sub(r"^[_✳⠂⠐*·]\s+", "", title)
    return f"{line}: tmux on {where}, pane {pane} ({command}: {title})"


def chrome() -> str:
    tab = jxa(CHROME)
    return f"Chrome, tab \"{tab['title']}\" ({tab['url']})"


def main() -> int:
    bundle = sys.argv[1] if len(sys.argv) > 1 else ""
    describe = {"com.googlecode.iterm2": iterm, "com.google.Chrome": chrome}.get(bundle)
    if describe is None:
        return 0
    try:
        print(describe())
    except Exception as e:
        print(f"front.py: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
