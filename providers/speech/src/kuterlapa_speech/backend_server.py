"""The recognition backend for another machine: `kuterlapa-speech
serve-backend`.

A machine without a good GPU records the speech itself and sends each
piece here, through `ssh host kuterlapa-speech serve-backend [backend]`
(the `remote` backend). This process loads the backend the other side
asks for, or else the one that this machine's speech.toml names, with
this machine's model for it, and answers on stdin and stdout, so that SSH
carries everything and no port is opened. When stdin closes, it exits.

Each request is one line of JSON, then the audio:

    {"op": "ping", "samples": 0}
    {"op": "detect", "allowed": ["pl", "en"], "samples": N}
    {"op": "transcribe", "language": "pl", "prompt": "...", "samples": N}

followed by N samples: mono float32, little-endian, 16 kHz. Each answer is
one line of JSON: {"ok": true}, {"probs": {...}}, {"text": "...",
"score": -0.3}, or {"error": "..."}. The first line, once the model is
loaded, is {"ready": true, "backend": "<name>", "picks_language": <bool>,
"available": [<the backends this machine can load>]}: with
picks_language the other side reads each piece once, without a language
(backends/__init__.py).
"""

import json
import sys

import numpy as np

from . import backends, config


def _read_exactly(stream, size):
    data = bytearray()
    while len(data) < size:
        chunk = stream.read(size - len(data))
        if not chunk:
            raise EOFError
        data += chunk
    return bytes(data)


def serve(wanted=""):
    # stdout carries the answers. Everything else, logs of the backend's
    # libraries too, goes to stderr, which SSH shows on the other side.
    out = sys.stdout.buffer
    sys.stdout = sys.stderr
    stdin = sys.stdin.buffer

    def answer(value):
        out.write((json.dumps(value, ensure_ascii=False) + "\n").encode())
        out.flush()

    settings = config.load()
    name = wanted or settings.backend or backends.default_backend()
    if not backends.known(name) or name.startswith("remote"):
        # A remote backend here would send the audio on again.
        answer({"error": f"no backend {name!r} here"})
        return 1
    name, backend = backends.load(name, backends.model_for(name, settings))
    # The first recognition loads the tokenizer and warms the GPU: seconds
    # that the user's first piece would wait for. The other side connects
    # in the background, so this costs nobody time.
    backend.transcribe_scored(np.zeros(16000, dtype=np.float32), "en", "")
    answer({"ready": True, "backend": name, "picks_language": getattr(backend, "picks_language", False),
            "available": [n for n in backends.available() if n != "remote"]})
    while line := stdin.readline():
        try:
            request = json.loads(line)
            audio = np.frombuffer(_read_exactly(stdin, 4 * int(request["samples"])), dtype="<f4")
        except EOFError:
            break
        except (ValueError, KeyError) as e:
            # The stream is out of step now: nothing after this can be read.
            answer({"error": f"bad request: {e}"})
            break
        try:
            if request["op"] == "ping":
                answer({"ok": True})
            elif request["op"] == "detect":
                answer({"probs": backend.detect(audio, request["allowed"])})
            elif request["op"] == "transcribe":
                text, score = backend.transcribe_scored(audio, request.get("language"), request.get("prompt", ""))
                answer({"text": text, "score": score})
            else:
                answer({"error": f"unknown op {request['op']!r}"})
        except Exception as e:  # keep serving after one bad piece
            answer({"error": repr(e)})
