"""kuterlapa-embed: the embedding provider for Kuterlapa.

It listens on ~/.local/state/kuterlapa/embed.sock. Requests, one line per
connection:

    embed <json>   {"kind": "query" | "document", "texts": ["...", ...]}
                   answers {"vectors": [[...], ...]} on one line
    status         the backend's name

The backend (mlx: a local model; openai: any OpenAI-compatible server;
remote: another machine's backend over SSH) is set in embed.toml. The
core starts the provider with a pipe on stdin; when the pipe closes, the
provider exits.

`kuterlapa-embed serve-backend` is the other side of `remote`: it serves
this machine's backend on stdin and stdout (backend_server.py).
"""

import datetime
import json
import os
import sys
import threading

from . import backends, config, localsocket


def log(msg):
    print(f"{datetime.datetime.now():%H:%M:%S} embed: {msg}", flush=True)


def serve(backend, settings):
    sock = config.EMBED_SOCKET
    listener = localsocket.Listener(sock)
    log(f"listening on {sock}")
    # One request at a time: the model is not shared between threads.
    while True:
        conn, line = listener.accept()
        with conn:
            verb, _, rest = line.partition(" ")
            try:
                if verb == "embed":
                    request = json.loads(rest)
                    texts = [str(t) for t in request.get("texts", [])]
                    if request.get("kind") == "query":
                        texts = [f"{settings.query_prefix}{t}" for t in texts]
                    answer = json.dumps({"vectors": backend.embed(texts) if texts else []})
                elif verb == "status":
                    answer = settings.backend
                else:
                    answer = f"error: unknown request {verb}"
            except Exception as e:  # keep the provider alive on a bad request
                log(f"failed: {e!r}")
                answer = f"error: {e}"
            conn.sendall((answer + "\n").encode())


def exit_when_stdin_closes():
    def wait():
        while sys.stdin.buffer.read(64):
            pass
        log("stdin closed, exiting")
        os._exit(0)

    threading.Thread(target=wait, daemon=True).start()


def main():
    # The core reads this log as UTF-8. Python on Windows would write a
    # pipe in the system's code page and fail on Polish letters.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    if sys.argv[1:] == ["serve-backend"]:
        from . import backend_server

        return backend_server.serve()
    exit_when_stdin_closes()
    settings = config.load()
    log(f"loading backend {settings.backend}, model {settings.model or '(none)'}")
    backend = backends.load(settings)
    log("ready")
    serve(backend, settings)


if __name__ == "__main__":
    sys.exit(main())
