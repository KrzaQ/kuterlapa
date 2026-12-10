"""Whisper on another machine, reached over SSH. For a computer without a
good GPU: it records here, and a Mac (or any machine with a backend)
recognizes.

The other machine needs kuterlapa-speech installed in ~/.local/bin, with
its own backend and model in its speech.toml. This backend starts
`ssh <host> ~/.local/bin/kuterlapa-speech serve-backend` and keeps it
running; backend_server.py describes what goes through it. SSH must log
in without a question (a key, BatchMode).

The other machine may be away when the provider starts (no network yet
after login, the Mac asleep), so nothing here waits for it or fails at
the start. Each recording checks the connection first and makes it again
if it is gone; a piece that still cannot reach it fails with
ConnectionError, which the provider shows to the user.

speech.toml:  backend = "remote"
              remote = "<host as ssh knows it>"

"remote" uses the backend that the other machine's speech.toml names.
"remote:<name>" asks it for that one (with its own model for it), for
example "remote:cohere". The other machine says, once connected, whether
its backend picks the language itself and which backends it has.
"""

import json
import queue
import subprocess
import threading

import numpy as np

COMMAND = "~/.local/bin/kuterlapa-speech serve-backend"

# How long to wait: for the other side to load its model, for an answer
# to a check, and for a piece to be recognized.
READY_WAIT = 120
PING_WAIT = 5
ANSWER_WAIT = 60


class Backend:
    # Until the other machine answers: Whisper's way, which works for any
    # backend (one that picks the language itself ignores the rest).
    picks_language = False

    def __init__(self, host, backend=""):
        if not host:
            raise SystemExit('speech.toml: backend "remote" needs `remote = "<ssh host>"`')
        self.host = host
        self.wanted = backend
        # The other machine's backends, from its first answer.
        self.remote_backends = []
        self.lock = threading.Lock()
        self.process = None
        self.answers = None
        self.prepare()

    def prepare(self):
        """Checks the connection, and makes it again if it is gone, in the
        background: the user starts speaking meanwhile."""
        threading.Thread(target=self._check, daemon=True).start()

    def _check(self):
        with self.lock:
            try:
                if self._alive():
                    self._exchange({"op": "ping"}, np.zeros(0, dtype="<f4"), PING_WAIT)
                    return
            except OSError as e:
                print(f"remote: {self.host}: no answer ({e}); connecting again", flush=True)
            try:
                self._connect()
            except OSError as e:
                print(f"remote: {self.host}: cannot connect: {e}", flush=True)

    def _alive(self):
        return self.process is not None and self.process.poll() is None

    def _connect(self):
        self._close()
        process = subprocess.Popen(
            ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15",
             self.host, f"{COMMAND} {self.wanted}".strip()],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        # Each connection has its own queue, so that a late answer on an
        # old one never passes for an answer on the new one.
        answers = queue.Queue()
        threading.Thread(target=self._read, args=(process.stdout, answers), daemon=True).start()
        threading.Thread(target=self._relay, args=(process.stderr,), daemon=True).start()
        self.process, self.answers = process, answers
        try:
            ready = self._answer(READY_WAIT)
        except RuntimeError as e:
            # The other side refused: no such backend there.
            self._close()
            raise ConnectionError(str(e)) from None
        self.picks_language = bool(ready.get("picks_language"))
        self.remote_backends = list(ready.get("available") or [])
        print(f"remote: {self.host}: backend {ready.get('backend')} ready", flush=True)

    @property
    def variants(self):
        """The other machine's backends, as this provider names them."""
        return [f"remote:{name}" for name in self.remote_backends]

    def close(self):
        """End the connection: the other machine's serve-backend exits and
        gives its memory back. The next piece connects again."""
        with self.lock:
            self._close()

    def _close(self):
        if self._alive():
            self.process.kill()
        self.process = None

    @staticmethod
    def _read(stream, answers):
        for line in stream:
            answers.put(line)
        answers.put(None)

    @staticmethod
    def _relay(stream):
        """The other side's log goes into this provider's log."""
        for line in stream:
            print(f"remote: {line.decode(errors='replace').rstrip()}", flush=True)

    def _answer(self, wait):
        try:
            line = self.answers.get(timeout=wait)
        except queue.Empty:
            self._close()
            raise TimeoutError(f"{self.host} did not answer in {wait} s") from None
        if line is None:
            self._close()
            raise ConnectionError(f"the connection to {self.host} ended")
        value = json.loads(line)
        if "error" in value:
            raise RuntimeError(f"{self.host}: {value['error']}")
        return value

    def _exchange(self, request, samples, wait):
        request = dict(request, samples=len(samples))
        self.process.stdin.write((json.dumps(request) + "\n").encode() + samples.tobytes())
        self.process.stdin.flush()
        return self._answer(wait)

    def _ask(self, request, audio):
        samples = np.asarray(audio, dtype="<f4")
        with self.lock:
            # A connection that broke since the check is made again once,
            # for this same piece.
            for attempt in (1, 2):
                try:
                    if not self._alive():
                        self._connect()
                    return self._exchange(request, samples, ANSWER_WAIT)
                except OSError as e:
                    self._close()
                    if attempt == 2:
                        raise ConnectionError(f"{self.host}: {e}") from None
                    print(f"remote: {self.host}: {e}; connecting again", flush=True)

    def detect(self, audio, allowed):
        """How likely each of the allowed languages is for this audio."""
        return self._ask({"op": "detect", "allowed": list(allowed)}, audio)["probs"]

    def transcribe(self, audio, language, prompt):
        return self.transcribe_scored(audio, language, prompt)[0]

    def transcribe_scored(self, audio, language, prompt):
        """The text, and how sure Whisper is of it."""
        value = self._ask({"op": "transcribe", "language": language, "prompt": prompt or ""}, audio)
        return value["text"], value["score"]


def load(host, backend=""):
    return Backend(host, backend)
