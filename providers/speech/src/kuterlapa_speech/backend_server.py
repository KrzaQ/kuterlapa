"""The recognition backend for another machine: `kuterlapa-speech
serve-backend`.

A machine without a good GPU records the speech itself and sends each
piece here, through `ssh host kuterlapa-speech serve-backend [backend]`
(the `remote` backend). It asks for a backend, or else gets the one in use
here, and the answers come on stdout, so that SSH carries everything and
no port is opened. When stdin closes, it exits.

The models stay in one place. When this machine's speech provider runs,
serve-backend only passes the requests on to it, through
~/.local/state/kuterlapa/speech-backend.sock, and the provider recognizes
with the models it has loaded: one copy of each, shared by this machine's
dictation and the other machine's. A model that only the other machine
uses leaves memory after `backend_release_after` seconds without use, like
any backend not in use here. Without a provider here, serve-backend loads
the model itself, with this machine's model for it.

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

On speech-backend.sock the first line from the client is "serve
<backend>" ("serve " for the one in use); then the same requests follow,
after the ready line.
"""

import json
import sys
import threading

import numpy as np

from . import backends, config, localsocket


def _read_exactly(stream, size):
    data = bytearray()
    while len(data) < size:
        chunk = stream.read(size - len(data))
        if not chunk:
            raise EOFError
        data += chunk
    return bytes(data)


def ready(name, backend):
    """The first answer, once the backend is loaded."""
    return {"ready": True, "backend": name, "picks_language": getattr(backend, "picks_language", False),
            "available": [n for n in backends.available() if n != "remote"]}


def handle(backend, request, audio):
    """The answer to one request."""
    if request["op"] == "ping":
        return {"ok": True}
    if request["op"] == "detect":
        return {"probs": backend.detect(audio, request["allowed"])}
    if request["op"] == "transcribe":
        text, score = backend.transcribe_scored(audio, request.get("language"), request.get("prompt", ""))
        return {"text": text, "score": score}
    return {"error": f"unknown op {request['op']!r}"}


def serve_requests(stream, answer, call):
    """Reads requests from `stream` until it ends; `call(request, audio)`
    gives each answer."""
    while line := stream.readline():
        try:
            request = json.loads(line)
            audio = np.frombuffer(_read_exactly(stream, 4 * int(request["samples"])), dtype="<f4")
        except EOFError:
            break
        except (ValueError, KeyError) as e:
            # The stream is out of step now: nothing after this can be read.
            answer({"error": f"bad request: {e}"})
            break
        try:
            answer(call(request, audio))
        except Exception as e:  # keep serving after one bad piece
            answer({"error": repr(e)})


def serve(wanted=""):
    # stdout carries the answers. Everything else, logs of the backend's
    # libraries too, goes to stderr, which SSH shows on the other side.
    out = sys.stdout.buffer
    sys.stdout = sys.stderr
    stdin = sys.stdin.buffer
    if _relay(wanted, stdin, out):
        return 0

    def answer(value):
        out.write((json.dumps(value, ensure_ascii=False) + "\n").encode())
        out.flush()

    settings = config.load()
    name = wanted or settings.backend or backends.default_backend()
    if not backends.known(name) or name.startswith("remote"):
        # A remote backend here would send the audio on again.
        answer({"error": f"no backend {name!r} here"})
        return 1
    print("serve-backend: no speech provider here; loading the model in this process", flush=True)
    name, backend = backends.load(name, backends.model_for(name, settings))
    # The first recognition loads the tokenizer and warms the GPU: seconds
    # that the user's first piece would wait for. The other side connects
    # in the background, so this costs nobody time.
    backend.transcribe_scored(np.zeros(16000, dtype=np.float32), "en", "")
    answer(ready(name, backend))
    serve_requests(stdin, answer, lambda request, audio: handle(backend, request, audio))
    return 0


def _relay(wanted, stdin, out):
    """Passes stdin to the speech provider's backends and its answers to
    stdout, until either side ends. False when no provider runs here."""
    try:
        conn = localsocket.connect(config.BACKEND_SOCKET, timeout=5)
    except OSError:
        return False
    # Loading a model takes seconds; answers wait for recognition.
    conn.settimeout(None)
    conn.sendall(f"serve {wanted}\n".encode())

    def send():
        try:
            while chunk := stdin.read1(65536):
                conn.sendall(chunk)
        except OSError:
            pass
        try:
            conn.shutdown(1)  # SHUT_WR: the provider sees the end
        except OSError:
            pass

    started = False
    with conn:
        while chunk := conn.recv(65536):
            out.write(chunk)
            out.flush()
            if not started:
                # Requests go only after the ready line: the provider reads
                # its first line on its own.
                started = True
                threading.Thread(target=send, daemon=True).start()
    return True


def serve_loaded(dictation):
    """In the speech provider: serve its backends on speech-backend.sock,
    one thread per connection."""
    listener = localsocket.Listener(config.BACKEND_SOCKET)
    while True:
        conn, line = listener.accept()
        threading.Thread(target=_serve_connection, args=(dictation, conn, line), daemon=True).start()


def _serve_connection(dictation, conn, line):
    def answer(value):
        conn.sendall((json.dumps(value, ensure_ascii=False) + "\n").encode())

    with conn:
        conn.settimeout(None)
        if not line.startswith("serve"):
            answer({"error": f"unknown request {line!r}"})
            return
        name = line[len("serve"):].strip() or dictation.backend_name
        if not backends.known(name) or name.startswith("remote"):
            answer({"error": f"no backend {name!r} here"})
            return
        try:
            backend = dictation.shared_backend(name)
        except Exception as e:  # noqa: BLE001 - the other side shows it
            answer({"error": f"cannot load {name}: {e}"})
            return
        dictation.log(f"serving backend {name} to another machine")
        answer(ready(name, backend))
        serve_requests(conn.makefile("rb"), answer,
                       lambda request, audio: dictation.serve_request(name, request, audio))
        dictation.log(f"stopped serving backend {name}")
