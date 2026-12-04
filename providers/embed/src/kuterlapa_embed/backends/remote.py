"""Embeddings on another machine, reached over SSH: a Mac with its MLX
model, for a computer that should not embed itself.

The other machine needs kuterlapa-embed installed in ~/.local/bin, with
its own backend and model in its embed.toml. This backend starts
`ssh <host> ~/.local/bin/kuterlapa-embed serve-backend` when it first
needs it and keeps it running; backend_server.py describes what goes
through it. SSH must log in without a question (a key, BatchMode).

The other machine may be away (the Mac asleep, no network yet after
login), so nothing here waits for it at the start. A request that finds
the connection gone makes it again once; if that fails too, the request
fails and memory search reports it.

embed.toml:  backend = "remote"
             remote = "<host as ssh knows it>"
"""

import json
import queue
import subprocess
import sys
import threading

COMMAND = "~/.local/bin/kuterlapa-embed serve-backend"

# How long to wait: for the other side to load its model, and for vectors.
READY_WAIT = 120
ANSWER_WAIT = 60


class Backend:
    def __init__(self, host):
        if not host:
            raise SystemExit('embed.toml: backend "remote" needs `remote = "<ssh host>"`')
        self.host = host
        self.lock = threading.Lock()
        self.process = None
        self.answers = None

    def _alive(self):
        return self.process is not None and self.process.poll() is None

    def _connect(self):
        self._close()
        process = subprocess.Popen(
            ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15",
             self.host, COMMAND],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        # Each connection has its own queue, so that a late answer on an
        # old one never passes for an answer on the new one.
        answers = queue.Queue()
        threading.Thread(target=self._read, args=(process.stdout, answers), daemon=True).start()
        threading.Thread(target=self._relay, args=(process.stderr,), daemon=True).start()
        self.process, self.answers = process, answers
        ready = self._answer(READY_WAIT)
        print(f"remote: {self.host}: backend {ready.get('backend')} ready", flush=True)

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
            print(f"remote: {line.decode(errors='replace').rstrip()}", file=sys.stdout, flush=True)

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

    def embed(self, texts):
        request = (json.dumps({"op": "embed", "texts": list(texts)}) + "\n").encode()
        with self.lock:
            for attempt in (1, 2):
                try:
                    if not self._alive():
                        self._connect()
                    self.process.stdin.write(request)
                    self.process.stdin.flush()
                    return self._answer(ANSWER_WAIT)["vectors"]
                except OSError as e:
                    self._close()
                    if attempt == 2:
                        raise ConnectionError(f"{self.host}: {e}") from None
                    print(f"remote: {self.host}: {e}; connecting again", flush=True)


def load(settings):
    return Backend(settings.remote)
