"""The embedding backend for another machine: `kuterlapa-embed
serve-backend`.

A machine that should not embed itself (no Apple Silicon, or a GPU that
other services need) sends its texts here, through `ssh host
kuterlapa-embed serve-backend` (the `remote` backend). This process loads
the backend that this machine's embed.toml names and answers on stdin
and stdout, so that SSH carries everything and no port is opened. When
stdin closes, it exits.

Each request and each answer is one line of JSON:

    {"op": "ping"}                       -> {"ok": true}
    {"op": "embed", "texts": ["...", …]} -> {"vectors": [[…], …]}

or {"error": "..."}. The first line, once the model is loaded, is
{"ready": true, "backend": "<name>"}. The texts come with their query
prefix already: the other side adds it, as for a local backend.
"""

import json
import sys

from . import backends, config


def serve():
    # stdout carries the answers. Everything else, logs of the backend's
    # libraries too, goes to stderr, which SSH shows on the other side.
    out = sys.stdout.buffer
    sys.stdout = sys.stderr
    settings = config.load()
    backend = backends.load(settings)

    def answer(value):
        out.write((json.dumps(value) + "\n").encode())
        out.flush()

    answer({"ready": True, "backend": settings.backend})
    for line in sys.stdin.buffer:
        try:
            request = json.loads(line)
            if request.get("op") == "ping":
                answer({"ok": True})
            elif request.get("op") == "embed":
                answer({"vectors": backend.embed([str(t) for t in request.get("texts", [])])})
            else:
                answer({"error": f"unknown op {request.get('op')!r}"})
        except Exception as e:  # keep serving after one bad request
            answer({"error": repr(e)})
