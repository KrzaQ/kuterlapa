"""The recognition backend for another machine: `kuterlapa-speech
serve-backend`.

A machine without a good GPU records the speech itself and sends each
piece here, through `ssh host kuterlapa-speech serve-backend` (the
`remote` backend). This process loads the backend that this machine's
speech.toml names and answers on stdin and stdout, so that SSH carries
everything and no port is opened. When stdin closes, it exits.

Each request is one line of JSON, then the audio:

    {"op": "ping", "samples": 0}
    {"op": "detect", "allowed": ["pl", "en"], "samples": N}
    {"op": "transcribe", "language": "pl", "prompt": "...", "samples": N}

followed by N samples: mono float32, little-endian, 16 kHz. Each answer is
one line of JSON: {"ok": true}, {"probs": {...}}, {"text": "...",
"score": -0.3}, or {"error": "..."}. The first line, once the model is loaded, is
{"ready": true, "backend": "<name>"}.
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


def serve():
    # stdout carries the answers. Everything else, logs of the backend's
    # libraries too, goes to stderr, which SSH shows on the other side.
    out = sys.stdout.buffer
    sys.stdout = sys.stderr
    stdin = sys.stdin.buffer
    settings = config.load()
    name, backend = backends.load(settings.backend, settings.model)
    # The first recognition loads the tokenizer and warms the GPU: seconds
    # that the user's first piece would wait for. The other side connects
    # in the background, so this costs nobody time.
    backend.transcribe_scored(np.zeros(16000, dtype=np.float32), "en", "")

    def answer(value):
        out.write((json.dumps(value, ensure_ascii=False) + "\n").encode())
        out.flush()

    answer({"ready": True, "backend": name})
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
