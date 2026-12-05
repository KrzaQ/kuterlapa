# /// script
# requires-python = ">=3.12"
# ///
"""Kuterlapa's native messaging host for Chrome.

Chrome starts it (through host.cmd) when the Kuterlapa extension connects,
one host for each Chrome profile, and talks to it over stdin and stdout:
each message is its length (4 bytes, native order) and JSON.

The host listens on a TCP port of 127.0.0.1 and writes the port and a
token to ~/.local/state/kuterlapa/chrome/<pid>.sock, as Kuterlapa's
sockets do on Windows (docs/protocol.md). A client (tools/windows/chrome.py)
sends the token line, then one request as a JSON line; the host passes it
to the extension and answers with the extension's answer as a JSON line.

The host ends when Chrome closes stdin.
"""

import itertools
import json
import os
import secrets
import socketserver
import struct
import sys
import threading
from pathlib import Path

TIMEOUT = 30

state_home = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
FOLDER = Path(state_home) / "kuterlapa" / "chrome"
SOCKET = FOLDER / f"{os.getpid()}.sock"
TOKEN = secrets.token_hex(16)

ids = itertools.count(1)
waiting: dict[int, tuple[threading.Event, list]] = {}
lock = threading.Lock()
out = sys.stdout.buffer


def send(message: dict) -> None:
    data = json.dumps(message).encode("utf-8")
    with lock:
        out.write(struct.pack("=I", len(data)) + data)
        out.flush()


def ask(request: dict) -> dict:
    """Sends a request to the extension and waits for its answer."""
    number = next(ids)
    done = threading.Event()
    box: list = []
    waiting[number] = (done, box)
    try:
        send({**request, "id": number})
        if not done.wait(TIMEOUT):
            return {"error": "the Kuterlapa extension did not answer in time"}
        return box[0]
    finally:
        waiting.pop(number, None)


def read_chrome() -> None:
    """Answers from the extension, until Chrome closes stdin."""
    inp = sys.stdin.buffer
    while True:
        head = inp.read(4)
        if len(head) < 4:
            break
        (length,) = struct.unpack("=I", head)
        body = inp.read(length)
        try:
            message = json.loads(body)
        except ValueError:
            continue
        entry = waiting.get(message.get("id"))
        if entry:
            entry[1].append(message)
            entry[0].set()
    SOCKET.unlink(missing_ok=True)
    os._exit(0)


class Client(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        self.connection.settimeout(TIMEOUT + 5)
        token = self.rfile.readline().decode("utf-8", "replace").strip()
        if not secrets.compare_digest(token, TOKEN):
            return
        line = self.rfile.readline().decode("utf-8", "replace")
        try:
            request = json.loads(line)
        except ValueError:
            answer = {"error": "the request is not JSON"}
        else:
            answer = ask(request)
        self.wfile.write((json.dumps(answer) + "\n").encode("utf-8"))


class Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = False


def main() -> None:
    server = Server(("127.0.0.1", 0), Client)
    port = server.server_address[1]
    FOLDER.mkdir(parents=True, exist_ok=True)
    SOCKET.write_text(f"{port} {TOKEN}", encoding="utf-8")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    read_chrome()


if __name__ == "__main__":
    try:
        main()
    finally:
        SOCKET.unlink(missing_ok=True)
