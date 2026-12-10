"""Cohere Transcribe 2 through MLX (mlx-audio). Apple Silicon Macs only.

Install with the extra: kuterlapa-speech[mlx] (mlx-audio 0.6.10 or newer
has the model). The checkpoints load as they are, without conversion:
CohereLabs/cohere-transcribe-2.0 (2B) or cohere-transcribe-2.0-nano
(450M), or a local folder with one of them (`cohere_model` in speech.toml).

How it differs from Whisper:
- It takes no prompt: no intro, dictionary or earlier text. Only
  replacements.txt corrects its text afterwards.
- It picks the language itself, also inside a sentence that mixes two.
  So it reads each piece once, with no language (`picks_language`), and
  does not report which language it heard.
- It gives no confidence, so `transcribe_scored` returns a constant score.
- "clean" mode drops fillers ("yyy", repeated words): it is meant for
  dictation. "verbatim" would keep them.
- It writes nothing for silence, so the hallucination lists matter less.
"""

from . import free_mlx_cache

DEFAULT_MODEL = "CohereLabs/cohere-transcribe-2.0"

MODE = "clean"

# The languages the model knows. A piece is read in one of them, or with
# none (the model picks).
LANGUAGES = {"ar", "de", "el", "en", "es", "fr", "it", "ja", "ko", "nl", "pl", "pt", "vi", "zh"}


class Backend:
    # The provider reads each piece once, without a language, instead of
    # detecting the language first.
    picks_language = True

    def __init__(self, model):
        from mlx_audio.stt.utils import load_model

        self.model = load_model(model)

    def detect(self, audio, allowed):
        """The model has no separate language detection: the first allowed
        language (the main one) is certain. Only the remote backend asks
        this; the provider here reads with `picks_language`."""
        return {language: 1.0 if i == 0 else 0.0 for i, language in enumerate(allowed)}

    def transcribe(self, audio, language, prompt):
        return self.transcribe_scored(audio, language, prompt)[0]

    def transcribe_scored(self, audio, language, prompt):
        """The text, and 0.0: the model gives no confidence. `prompt` is
        ignored. A language the model does not know means no language."""
        if language not in LANGUAGES:
            language = None
        result = self.model.generate(audio, language=language, transcript_mode=MODE)
        free_mlx_cache()
        return result.text.strip(), 0.0

    def close(self):
        self.model = None


def load(model):
    return Backend(model)
