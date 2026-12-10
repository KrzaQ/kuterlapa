"""Speech recognition backends.

A backend turns a piece of audio into text. It is the only part of the
speech provider that depends on the system: recording, cutting at pauses,
dictionaries and replacements are shared.

Each backend module has:
    DEFAULT_MODEL           the model to use when speech.toml names none
    load(model) -> Backend  load the model once
and a Backend has:
    detect(audio, allowed) -> {language: probability}
    transcribe(audio, language, prompt) -> str
    transcribe_scored(audio, language, prompt) -> (str, score)
                            the score compares readings of one piece in
                            different languages: higher is surer
    picks_language          optional, True: the model finds the language
                            itself, so the provider reads each piece once
                            with language None and does not call detect
where audio is mono float32 numpy data at 16 kHz.

"remote" is not a model on this machine: it sends the audio to another
machine's backend over SSH (remote.py). Plain "remote" uses the backend
that the other machine's speech.toml names; "remote:<name>" asks it for
that backend, for example "remote:cohere".
"""

import importlib.util
import platform
import sys

BACKENDS = ("mlx", "faster-whisper", "cohere", "remote")


def known(name):
    """Whether `name` is a backend: one of BACKENDS, or "remote:<name>"
    with a backend of the other machine."""
    kind, _, remote_backend = name.partition(":")
    if kind == "remote" and remote_backend:
        return remote_backend in BACKENDS and remote_backend != "remote"
    return name in BACKENDS


def default_backend():
    """MLX on Apple Silicon Macs, faster-whisper anywhere else."""
    if sys.platform == "darwin" and platform.machine() == "arm64":
        return "mlx"
    return "faster-whisper"


def available(remote=""):
    """The backends this installation can load: their packages are there
    (and "remote" has a host)."""
    def has(package):
        try:
            return importlib.util.find_spec(package) is not None
        except (ImportError, ValueError):
            return False

    names = []
    if has("mlx_audio"):
        names += ["mlx", "cohere"]
    if has("faster_whisper"):
        names.append("faster-whisper")
    if remote:
        names.append("remote")
    return names


def release(backend):
    """Give the backend's memory back: its close() (a model drops its
    weights, a remote backend ends its connection, and so the other
    machine's process), then MLX's buffers."""
    close = getattr(backend, "close", None)
    if close is not None:
        close()
    import gc
    gc.collect()
    free_mlx_cache()


def free_mlx_cache():
    """MLX keeps freed buffers for reuse, and never gives them back: after
    an hour of dictation the provider held 4 GB of them next to Cohere's
    4 GB of weights. Backends call this after each piece."""
    mx = sys.modules.get("mlx.core")
    if mx is not None:
        mx.clear_cache()


def model_for(name, settings):
    """The model setting of backend `name`: `cohere_model` for Cohere,
    `model` for the Whisper backends."""
    return settings.cohere_model if name == "cohere" else settings.model


def load(name, model, remote=""):
    """Load the backend `name` with `model` (empty: the backend's default).
    `remote` is the SSH host of the "remote" backend."""
    name = name or default_backend()
    if name == "remote" or name.startswith("remote:"):
        from . import remote as module
        return name, module.load(remote, name.partition(":")[2])
    if name == "mlx":
        from . import mlx as module
    elif name == "faster-whisper":
        from . import faster_whisper as module
    elif name == "cohere":
        from . import cohere as module
    else:
        raise SystemExit(f"unknown speech backend {name!r}; choose one of {', '.join(BACKENDS)}")
    return name, module.load(model or module.DEFAULT_MODEL)
