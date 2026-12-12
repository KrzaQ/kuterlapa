"""Paths and settings.

Files follow the XDG base directory layout:
    ~/.config/kuterlapa/speech.toml        settings (all optional)
    ~/.config/kuterlapa/dictionary.txt     words for Whisper's context
    ~/.config/kuterlapa/replacements.txt   fixes applied after recognition
    ~/.config/kuterlapa/sessions/<name>/   a session's own dictionary.txt and
                                           replacements.txt, used first
    ~/.config/kuterlapa/hallucinations/    <language>.txt: more phrases that
                                           Whisper invents on silence
    ~/.local/share/kuterlapa/recordings/   recordings and their text
    ~/.local/state/kuterlapa/              sockets
"""

import os
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


def _base(variable, fallback):
    root = os.environ.get(variable) or str(Path.home() / fallback)
    return Path(root) / "kuterlapa"


CONFIG = _base("XDG_CONFIG_HOME", ".config")
DATA = _base("XDG_DATA_HOME", ".local/share")
STATE = _base("XDG_STATE_HOME", ".local/state")

SPEECH_SOCKET = STATE / "speech.sock"
# The backends that the provider has loaded, for serve-backend: another
# machine then uses the same models (backend_server.py).
BACKEND_SOCKET = STATE / "speech-backend.sock"
CORE_SOCKET = STATE / "core.sock"

# The system's own sounds for start, stop and errors.
_SOUNDS = {
    "darwin": ("/System/Library/Sounds/Tink.aiff", "/System/Library/Sounds/Pop.aiff",
               "/System/Library/Sounds/Basso.aiff"),
    "win32": (r"C:\Windows\Media\Speech On.wav", r"C:\Windows\Media\Speech Off.wav",
              r"C:\Windows\Media\Windows Critical Stop.wav"),
}.get(sys.platform, ("", "", ""))


@dataclass
class Settings:
    # Recognition backend: "mlx", "faster-whisper", "cohere" or "remote".
    # Empty: MLX on Apple Silicon Macs, faster-whisper elsewhere. "cohere"
    # is Cohere Transcribe 2 through MLX: no prompt, it picks the language
    # itself (backends/cohere.py). "remote" sends the audio over SSH to
    # another machine's backend (backends/remote.py). Kuterlapa's
    # "speech-backend" action and its model's speech_backend tool change
    # this line.
    backend: str = ""
    # The SSH host of the "remote" backend, as ssh knows it.
    remote: str = ""
    # A model id or a local folder with a model for the Whisper backends
    # (mlx, faster-whisper). Empty: Whisper large-v3-turbo.
    model: str = ""
    # The same for the "cohere" backend. Empty:
    # CohereLabs/cohere-transcribe-2.0.
    cohere_model: str = ""
    # The language of the speech (ISO 639-1, such as "pl"). Empty: Whisper
    # detects it in each piece.
    language: str = ""
    # The languages the user speaks, the main one first, for example
    # ["pl", "en"]. Whisper then detects the language of each piece and
    # takes the most likely of these, so it never writes another language
    # (Chinese letters in noise), and English speech is not translated into
    # Polish, as a fixed `language` does. It replaces `language`.
    languages: list[str] = field(default_factory=list)
    # The first sentence of Whisper's context: the language and style of
    # the speech, written in that language. Empty: none.
    prompt_intro: str = ""
    # Input device name; empty means the system default.
    microphone: str = ""
    # Close the microphone after this many seconds without a recording, so
    # macOS stops showing its microphone indicator. 0 keeps it open. While
    # it is open, the first words before a button press are kept too.
    microphone_idle_close: float = 30.0
    # A backend other than the one in use leaves memory after this many
    # seconds without use (Cohere holds 4 GB, Whisper 1.6 GB), and loads
    # again when it is chosen. The one in use always stays. 0 keeps all.
    backend_release_after: float = 300.0
    # Never use the network: models come only from local folders or from
    # what Hugging Face's cache holds already, and its libraries send no
    # telemetry. A model named by its id that is not in the cache then
    # fails to load instead of being downloaded.
    offline: bool = False
    # A recording started with "start-auto" (a chat message) ends by itself
    # after this much silence following speech. After `countdown_after`
    # seconds of silence the core shows a countdown.
    auto_finish: float = 3.0
    countdown_after: float = 1.0
    # ...but never before this many seconds from the start of the recording.
    auto_finish_min: float = 10.0
    # Word lists for Whisper's context, most important first.
    dictionaries: list[str] = field(default_factory=lambda: [str(CONFIG / "dictionary.txt")])
    replacements: str = str(CONFIG / "replacements.txt")
    recordings: str = str(DATA / "recordings")
    # Sounds at start, stop and on errors. Empty disables a sound.
    sound_start: str = _SOUNDS[0]
    sound_stop: str = _SOUNDS[1]
    sound_error: str = _SOUNDS[2]


def ui_polish():
    """Whether Kuterlapa speaks Polish to the user: `language = "pl"` in
    the core's config.toml. English otherwise."""
    try:
        with (CONFIG / "config.toml").open("rb") as f:
            return str(tomllib.load(f).get("language", "")).strip() == "pl"
    except (OSError, tomllib.TOMLDecodeError):
        return False


def load():
    """Read speech.toml. Unknown keys are an error, so a typo is visible."""
    path = CONFIG / "speech.toml"
    settings = Settings()
    if not path.exists():
        return settings
    with path.open("rb") as f:
        values = tomllib.load(f)
    for key, value in values.items():
        if not hasattr(settings, key):
            raise SystemExit(f"{path}: unknown setting {key!r}")
        if isinstance(value, str):
            value = os.path.expanduser(value)
        elif isinstance(value, list):
            value = [os.path.expanduser(v) if isinstance(v, str) else v for v in value]
        setattr(settings, key, value)
    if settings.offline:
        go_offline()
    return settings


def go_offline():
    """Tell Hugging Face's libraries to stay off the network. They read
    these when they are imported, and the backends import them only when
    they load a model, after this."""
    for name in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_DATASETS_OFFLINE",
                 "HF_HUB_DISABLE_TELEMETRY", "HF_HUB_DISABLE_IMPLICIT_TOKEN"):
        os.environ[name] = "1"


def save_backend(name):
    """Write `backend = "<name>"` to speech.toml: change the line that sets
    it, or add one at the top. Comments and other lines stay as they are."""
    path = CONFIG / "speech.toml"
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True) if path.exists() else []
    line = f'backend = "{name}"\n'
    for i, old in enumerate(lines):
        # Only top-level keys come before the first [table].
        if old.lstrip().startswith("["):
            lines.insert(0, line)
            break
        if old.split("=", 1)[0].strip() == "backend":
            lines[i] = line
            break
    else:
        lines.insert(0, line)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".toml.new")
    temporary.write_text("".join(lines), encoding="utf-8")
    os.replace(temporary, path)
