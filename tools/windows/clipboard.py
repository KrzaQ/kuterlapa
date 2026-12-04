# /// script
# requires-python = ">=3.12"
# ///
"""The Windows clipboard for Kuterlapa's model tools.

    uv run --script clipboard.py read [chars]   what the clipboard holds: text,
                                                or the names of files, or what
                                                kind of data it is
    uv run --script clipboard.py write <text>   put text on the clipboard
    uv run --script clipboard.py paste          paste into the window in front
                                                (ctrl+V), the way the user
                                                would; the model does not see
                                                what it pastes

A password manager (KeePass, for example) marks a password it copies so
that clipboard history and monitors leave it out. Then `read` does not show
it, but `paste` still pastes it.
"""

import ctypes
import os
import socket
import sys
import time
from ctypes import wintypes
from pathlib import Path

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32")

user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.GetClipboardData.restype = wintypes.HANDLE
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.SetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
user32.EnumClipboardFormats.argtypes = [wintypes.UINT]
user32.EnumClipboardFormats.restype = wintypes.UINT
user32.GetClipboardFormatNameW.argtypes = [wintypes.UINT, wintypes.LPWSTR, ctypes.c_int]
user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
user32.RegisterClipboardFormatW.restype = wintypes.UINT
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
shell32.DragQueryFileW.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]

CF_UNICODETEXT = 13
CF_HDROP = 15
GMEM_MOVEABLE = 0x0002

# Formats with which password managers keep a copied secret out of
# clipboard history and clipboard monitors.
SECRET_MARKS = ["ExcludeClipboardContentFromMonitorProcessing", "Clipboard Viewer Ignore"]
STANDARD_NAMES = {1: "text (ANSI)", 2: "bitmap", 7: "text (OEM)", 8: "image (DIB)", 13: "text", 15: "files",
                  16: "locale", 17: "image (DIBV5)"}


class Clipboard:
    """The clipboard, opened for as short a time as possible: while this
    process holds it, no other program can use it."""

    def __enter__(self):
        for _ in range(20):
            if user32.OpenClipboard(None):
                return self
            time.sleep(0.05)
        raise SystemExit("error: another program holds the clipboard")

    def __exit__(self, *_):
        user32.CloseClipboard()


def secret():
    return any(user32.IsClipboardFormatAvailable(user32.RegisterClipboardFormatW(name)) for name in SECRET_MARKS)


def formats():
    names, current = [], 0
    while current := user32.EnumClipboardFormats(current):
        buffer = ctypes.create_unicode_buffer(256)
        if user32.GetClipboardFormatNameW(current, buffer, 256):
            names.append(buffer.value)
        else:
            names.append(STANDARD_NAMES.get(current, f"format {current}"))
    return names


def read(limit):
    with Clipboard():
        if secret():
            return ("The clipboard holds something a password manager marked as secret, so it is not shown. "
                    "clipboard_paste still pastes it.")
        if user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            handle = user32.GetClipboardData(CF_UNICODETEXT)
            pointer = kernel32.GlobalLock(handle)
            try:
                text = ctypes.wstring_at(pointer)
            finally:
                kernel32.GlobalUnlock(handle)
            if text:
                more = f"\n({len(text) - limit} more characters)" if len(text) > limit else ""
                return f"Text, {len(text)} characters:\n{text[:limit]}{more}"
        if user32.IsClipboardFormatAvailable(CF_HDROP):
            handle = user32.GetClipboardData(CF_HDROP)
            count = shell32.DragQueryFileW(handle, 0xFFFFFFFF, None, 0)
            files = []
            for i in range(count):
                buffer = ctypes.create_unicode_buffer(32768)
                shell32.DragQueryFileW(handle, i, buffer, 32768)
                files.append(buffer.value)
            return "Files:\n" + "\n".join(files)
        kinds = formats()
        return f"No text. The clipboard holds: {', '.join(kinds[:8])}" if kinds else "The clipboard is empty."


def write(text):
    data = text.encode("utf-16-le") + b"\0\0"
    memory = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
    pointer = kernel32.GlobalLock(memory)
    ctypes.memmove(pointer, data, len(data))
    kernel32.GlobalUnlock(memory)
    with Clipboard():
        user32.EmptyClipboard()
        # The clipboard owns the memory from now on.
        if not user32.SetClipboardData(CF_UNICODETEXT, memory):
            raise SystemExit(f"error: Windows refused the text ({ctypes.get_last_error()})")
    return f"Put {len(text)} characters on the clipboard."


def front_window():
    buffer = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(user32.GetForegroundWindow(), buffer, 512)
    return buffer.value or "?"


def shell(request):
    """A request to Kuterlapa's shell, like the controller's keys: on
    Windows the socket file holds a port and a token (docs/protocol.md)."""
    state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "kuterlapa"
    port, token = (state / "shell.sock").read_text(encoding="utf-8").split()
    with socket.create_connection(("127.0.0.1", int(port)), timeout=5) as conn:
        conn.sendall(f"{token}\n{request}\n".encode())
        data = b""
        while chunk := conn.recv(4096):
            data += chunk
    return data.decode("utf-8").strip()


def paste():
    with Clipboard():
        empty = not formats()
    if empty:
        return "error: the clipboard is empty"
    window = front_window()
    try:
        answer = shell("key ctrl+v")
    except OSError as e:
        answer = str(e)
    return f"Pasted into {window}." if answer == "ok" else f"error: the paste did not happen: {answer}"


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    command, *args = sys.argv[1:] or [""]
    if command == "read":
        limit = min(int(args[0]) if args and args[0].isdigit() else 6000, 30000)
        print(read(limit))
    elif command == "write":
        print(write(" ".join(args)))
    elif command == "paste":
        print(paste())
    else:
        print("usage: clipboard.py read [chars] | write <text> | paste")


if __name__ == "__main__":
    main()
