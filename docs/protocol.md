# Protocol between the parts

Kuterlapa has three kinds of parts. Each runs as its own process, so each
can be replaced without touching the others:

- **Core** (`kuterlapa`, Rust): the same on every system. It decides what a
  button does and where dictated text goes.
- **Platform shell** (on macOS: `Kuterlapa.app`, Swift): reads the
  controller, types text, presses keys, holds the system permissions. It
  starts the core.
- **Speech provider** (default: `kuterlapa-speech`, Python with MLX
  Whisper): records speech and turns it into text. The core starts it. Any
  program that follows the speech part of this protocol works.

They talk over Unix sockets in `~/.local/state/kuterlapa/` (or
`$XDG_STATE_HOME/kuterlapa/`). Each connection carries one request: one line
of UTF-8 text. The server answers with one line and closes the connection.
An answer is `ok`, a status line, or `error: <message>`.

On Windows, `~` is the user's profile folder. Python on Windows has no
Unix sockets, so there a server listens on TCP at `127.0.0.1`, on a port
the system chooses. At the socket's path it writes a file with one line:
`<port> <token>`, where the token is 32 random hex digits. A client reads
the file, connects to the port and sends the token as its first line,
then the request. The server closes a connection with a wrong token
without an answer. Only the user can read their profile folder, so the
token keeps other users out, as the 0600 permission does on Unix.
`core/src/socket.rs` and `localsocket.py` in each provider implement it.

## Core: `core.sock`

| Request | From | Meaning |
|---|---|---|
| `press <name>` | shell | A controller button went down. Names: `A B X Y L R ZL ZR + - Share Up Down Left Right L3 R3`. |
| `release <name>` | shell | The button went up. The core turns presses and releases into gestures: a single press, a double press (`X double` in mapping.json) or a hold (`Y hold`). |
| `button <key>` | CLI | Run the action for a key directly, without gestures: `button A`, `button X double`. |
| `dictate <text>` | speech provider | Type the text, and remember it as dictation so that `erase-dictation` can remove it. |
| `countdown <s>` / `countdown cancel` | speech provider | A pause in a `start-auto` recording: the message sends itself in `s` seconds, unless speech returns. The overlay shows a shrinking bar. |
| `auto-finish` | speech provider | The pause was long enough: finish the chat message as if the user pressed the button. |
| `state <what> on\|off` | providers | The speech provider reports `listening`, the voice provider `speaking`. The core runs its hooks (config.toml `[hooks]`, see `core/src/hooks.rs`). |
| `speech <request>` | CLI | Pass the request to the speech provider. |
| `say <text>` | CLI | Read the text aloud with the voice provider. |
| `voice <request>` | CLI | Pass the request (`stop`, `status`) to the voice provider. |
| `type <text>` | CLI | Type the text. |
| `key <combo>` | CLI | Press a key combination. |
| `status` | CLI | State of the parts. |

## Platform shell: `shell.sock`

| Request | Meaning |
|---|---|
| `type <text>` | Type the text into the active window. |
| `key <combo>` | Press a key combination, for example `Return` or `ctrl+Left`. |
| `erase <n>` | Press Backspace `n` times. |
| `mouse <what>` | `click`, `double-click` or `right-click` at the pointer. |
| `sticks <json>` | What the analog sticks do, for example `{"leftstick": "scroll", "rightstick": "mouse"}`. The shell moves the pointer and scrolls by itself. |
| `overlay <json>` | Show the overlay with this state, or hide it (`{"visible": false}`). |
| `frontmost` | The identifier of the application in front: a bundle id on macOS, the process name without `.exe` on Windows (`chrome`, `WindowsTerminal`). |
| `window` | The application in front and its focused window's title: `<bundle id>\t<name>\t<title>`. |
| `status` | State of the shell, for example its permissions. |
| `screen` | Screenshot of the main display, scaled to points: `<path> <width> <height>`. Needs the Screen Recording permission. |
| `ui` | The usable elements of the window in front, numbered, one per line, written to a file: answers its path. |
| `press <n>` | Press element `n` from the last `ui` list (or click its middle). |
| `click <x> <y> [how]` | `click`, `double-click` or `right-click` at a point. |
| `scroll <x> <y> <dx> <dy>` | Scroll at a point by pixels. |
| `apps` | Running applications, joined with ` \| `; `*` marks the one in front. |
| `activate <name>` | Bring an application to the front, or open it. |
| `windows` | All windows, numbered, with their virtual desktop (and the profile of a Chrome window), joined with ` \| `. |
| `focus <n>` | Go to window `n` from the last `windows` list: its desktop, then raise it. |
| `desktop <n\|left\|right>` | Go to a virtual desktop. |

Points are screen coordinates with 0,0 in the top left corner of the main
display. The core's MCP server offers these to the model as the
`computer_*` tools (`core/src/computer.rs`).

On Windows the model sees one monitor: the one with the window in front.
Its coordinates have 0,0 in that monitor's top left corner, and `screen`
captures only it. Each `screen` and `ui` picks the monitor again, and
`click` and `scroll` use the monitor of the last one. `ui` names the
monitor in its header when there are several, and `windows` gives each
window's monitor, numbered in columns from the left, each column from
the top. `screen <n>` captures monitor n, and clicks then use it.
`click-points` takes Windows' screen pixels.

Key combinations: modifiers `cmd`, `ctrl`, `alt` (`option`), `shift`, and
one key, joined with `+`. On Windows `cmd` is Ctrl, so that the same
mapping works on both systems, and `win` is the Windows key. Key names: letters, digits, `Return`, `Tab`,
`Space`, `Backspace`, `Escape`, `Left`, `Right`, `Up`, `Down`, `PageUp`,
`PageDown`, `Home`, `End`, `F1`…`F20`. Case does not matter.

## Speech provider: `speech.sock`

| Request | Meaning |
|---|---|
| `toggle` | Start recording, or stop it. |
| `start-auto` | Start a recording that ends by itself after a pause (3 s of silence, not before 10 s from the start; see `speech.toml`). |
| `cancel` | Stop recording. Drop the text not sent yet. |
| `finish` | Stop recording and answer only after the last text is sent: `stopped`, or `idle` if there was no recording. |
| `private [on\|off\|toggle]` | Private mode: speech is still recognized, but no recording or its text is saved, and the log leaves out what was said. Answers `on` or `off`. kuterlapa-speech keeps it after a restart. |
| `backends` | The recognition backends, as JSON: `{"active": "mlx", "available": ["mlx", "cohere"]}`. |
| `backend <name>` | Recognize with this backend from now on, and keep it (kuterlapa-speech writes it to `speech.toml`). Answers `ok` once the model is loaded, or `error: …`. |

The provider sends recognized text to the core as `dictate <text>`, piece
by piece, while the user speaks. It sends `state listening on` when
recording starts and `state listening off` when it stops.

## Voice provider: `voice.sock`

Reads text aloud. Default: `kuterlapa-voice`, with the backends `say`,
`command` and `mlx`.

| Request | Meaning |
|---|---|
| `say <text>` | Read the text aloud, after anything still being read. Answers at once. |
| `stop` | Stop reading and drop what is waiting. |
| `status` | `speaking` or `idle`. |

The provider sends `state speaking on` to the core when it starts to read,
and `state speaking off` when nothing is left to read.

## Embedding provider: `embed.sock`

Turns text into vectors for search by meaning (the `memory_search` tool).
Default: `kuterlapa-embed`, with the backends `mlx` (a local model) and
`openai` (any OpenAI-compatible server), set in `embed.toml`.

| Request | Meaning |
|---|---|
| `embed <json>` | `{"kind": "query" \| "document", "texts": [...]}`; answers `{"vectors": [[...], ...]}` on one line, each vector of length 1. |
| `status` | The backend's name. |

## Process lifetime

The parent starts the child with a pipe on its standard input and never
writes to it. When the parent exits, the pipe closes, and the child exits
too. So no part outlives the one that started it.
