# kuterlapa-speech

A speech provider for Kuterlapa (see `docs/protocol.md`). It keeps a
Whisper model in memory, records the microphone, cuts the speech at pauses
and transcribes each piece. The Kuterlapa core types the text.

Recognition backends (`src/kuterlapa_speech/backends/`), one extra each:

| Backend | Systems | Install |
|---|---|---|
| `mlx` | Apple Silicon Macs | `kuterlapa-speech[mlx]` |
| `cohere` | Apple Silicon Macs: Cohere Transcribe 2, not Whisper | `kuterlapa-speech[mlx]` |
| `faster-whisper` | Linux, Windows (NVIDIA GPU or CPU); not tested yet | `kuterlapa-speech[faster-whisper]` |
| `remote` | any: another machine recognizes, over SSH | `kuterlapa-speech` (no extra) |

With `remote`, this machine records the microphone and sends each piece
to `kuterlapa-speech serve-backend` on another machine, through
`ssh <host>`. That machine needs kuterlapa-speech in `~/.local/bin`, with
its own backend in its own speech.toml. SSH must log in without a
question. Each recording first checks the connection and makes it again
if it is gone, so the other machine may come later than the provider.

On the machine that recognizes, `serve-backend` loads no model when that
machine's own speech provider runs: it passes the pieces to the provider
(`speech-backend.sock`), which recognizes with the models it has loaded.
So each model is in memory once, shared by both machines' dictation, and
the pieces take turns on the GPU. Without a provider there,
`serve-backend` loads the model itself.

`cohere` takes no prompt: the intro, the dictionaries and the earlier
text do nothing, and only replacements.txt corrects its text. It finds
the language of each piece itself, also when two languages are mixed,
and drops fillers. Kuterlapa's `speech-backend` action switches between
the backends while it runs, and writes the choice to speech.toml. A
backend that is not in use leaves memory after 5 minutes
(`backend_release_after`), so switching back within them is instant.

To see how another backend reads your own speech, compare it with what
Whisper typed, on the saved recordings:

```bash
kuterlapa-speech compare --backend cohere --count 40 --out comparison.html
```

The page shows each recording whose words differ, with the differences
marked. Neither text is a reference: you judge which is right.

The core starts the provider as a child process. To run it alone:

```bash
uv run --extra mlx kuterlapa-speech
```

Settings: `~/.config/kuterlapa/speech.toml`. See `config/speech.toml.example`
in the repository.
