"""One-line requests over local sockets, as core/src/socket.rs describes.

Each connection carries one request line and gets one answer line. On
Unix the socket is a Unix domain socket that only its owner may open.
Python on Windows has no Unix sockets, so there a server listens on TCP
at 127.0.0.1 and writes "<port> <token>" to the socket's path. A client
reads that file and sends the token as its first line.

The same file is in speech, voice and embed, which are installed apart.
Keep the copies the same.
"""

import os
import secrets
import socket
import sys

WINDOWS = sys.platform == "win32"


def _read_lines(conn, count):
    """The first `count` lines from `conn`; "" for each one that is missing."""
    data = b""
    while data.count(b"\n") < count:
        chunk = conn.recv(65536)
        if not chunk:
            break
        data += chunk
    lines = data.decode("utf-8").split("\n")[:count]
    return lines + [""] * (count - len(lines))


class Listener:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            path.unlink()
        if WINDOWS:
            self.token = secrets.token_hex(16)
            self.sock = socket.create_server(("127.0.0.1", 0))
            port = self.sock.getsockname()[1]
            # Written whole and then renamed, so that a client never reads
            # half of it.
            partial = path.with_suffix(".partial")
            partial.write_text(f"{port} {self.token}\n", encoding="utf-8")
            os.replace(partial, path)
        else:
            self.token = None
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.sock.bind(str(path))
            os.chmod(path, 0o600)
            self.sock.listen(4)

    def accept(self):
        """The next connection and its request line. A connection without
        the right token is closed and skipped."""
        while True:
            conn, _ = self.sock.accept()
            if self.token is None:
                return conn, _read_lines(conn, 1)[0]
            token, line = _read_lines(conn, 2)
            if secrets.compare_digest(token, self.token):
                return conn, line
            conn.close()


def connect(path, timeout):
    """A connection to the server at `path`, ready for the request line."""
    if WINDOWS:
        try:
            port, token = path.read_text(encoding="utf-8").split()
            port = int(port)
        except ValueError:
            # Callers handle connection failures as OSError.
            raise OSError(f"{path} holds no port and token") from None
        conn = socket.create_connection(("127.0.0.1", port), timeout=timeout)
        conn.sendall(f"{token}\n".encode())
        return conn
    conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    conn.settimeout(timeout)
    conn.connect(str(path))
    return conn


def request(path, line, timeout=10):
    """Sends one line to the server at `path` and returns its answer."""
    with connect(path, timeout) as conn:
        conn.sendall((line.replace("\n", " ") + "\n").encode())
        data = b""
        while chunk := conn.recv(65536):
            data += chunk
        return data.decode("utf-8").strip()
