# Kuterlapa

Control a Mac or a Windows PC with your voice and a game controller, with
as little typing and clicking as possible.

Kuterlapa is a menu bar app on macOS and a tray app on Windows. A
controller button starts dictation; a local model (Whisper, or Cohere
Transcribe 2 on a Mac) turns speech into text, sentence by sentence, and
Kuterlapa types it into the active window. A computer without a good GPU
can let another one recognize over SSH. Other buttons talk to a language model (Claude
through Claude Code, or a local model through pi), edit a draft by voice
before it is typed, read answers aloud, or send keys and run commands. The
mapping is a JSON file.

The models get tools: they can see and use the computer (screenshots, the
accessibility tree, clicks, keys, windows and desktops), call your own
programs described by small TOML files, keep notes for later and search
notes and past conversations by meaning. A tool can ask you first, and
you answer with a button.

**[See the tour with screenshots](docs/tour.md).**

Status: a personal project, used every day by its first user, on macOS
and Windows.

## Parts

Three kinds of processes, so each part can be replaced on its own
(`docs/protocol.md`):

- `core/`: `kuterlapa`, the core (Rust). The same on every system. It maps
  buttons to actions and sends dictated text where it belongs. The same
  binary is also the command-line client (`kuterlapa press A`,
  `kuterlapa status`).
- `lejce/`: [Lejce](https://github.com/KrzaQ/lejce), a git submodule. The
  core runs the models' engines (Claude Code, pi) through it.
- `shells/macos/`: the macOS shell, `Kuterlapa.app` (Swift, AppKit), in
  `Sources/Kuterlapa/`:
  - `Input/`: game controller buttons,
  - `Output/`: keystrokes and typed text,
  - `Control/`: Unix sockets, and what the models see and do on screen,
  - `Overlay/`, `View/`: the overlay and the chat view,
  - `App/`: start-up, the core process, the menu bar icon.
- `shells/windows/`: the Windows shell, `Kuterlapa.exe` (C#, .NET 10).
  It reads the controller through SDL 3, types text, presses keys, moves
  the pointer, and shows the overlay and the chat view (WebView2). The
  models see and use the screen through UI Automation.
  A shell for Linux can follow; the core does not change.
- `providers/speech/`: `kuterlapa-speech`, a speech provider (Python).
  Backends: Whisper through MLX or faster-whisper, Cohere Transcribe 2
  through MLX, or another machine's backend over SSH, which shares the
  models that machine's provider has loaded. Any program that follows the
  speech protocol can replace it.
- `providers/voice/`: `kuterlapa-voice`, a voice provider that reads text aloud
  (`kuterlapa say "…"`). Backends: macOS `say`, any command, or a local
  mlx-audio model that can clone a voice from a reference clip.
- `providers/embed/`: `kuterlapa-embed`, an embedding provider for search by
  meaning. Backends: a local Qwen3-Embedding model (MLX) or any server
  with the OpenAI embeddings API.
- `view/`: the chat view, a web page inside the app (marked, KaTeX and
  highlight.js are included, so it works offline).
- `tools/macos/`: tools for the models on macOS: Chrome tabs and pages
  (`chrome.js`, through AppleScript), iTerm tabs, the clipboard,
  KeePassXC.
- `tools/windows/`: tools for the models on Windows: the clipboard,
  Windows Terminal through UI Automation (`terminal.py`), with the
  terminal of the current virtual desktop first, and Chrome tabs and pages
  (`chrome.py`), through Kuterlapa's Chrome extension and its native host
  (`chrome/`).
- `tools/shared/`: tools for both systems: tmux and Claude Code in tmux
  panes, here or on hosts over SSH (`tmux.py`; on Windows, "local" is
  tmux in WSL), and Chrome bookmark, history and profile search
  (`chrome_data.py`). `tools/shared/sites/` holds site packs: actions for
  one site (WhatsApp, Messenger), which the models find with
  `chrome_actions` and run with `chrome_do`. The tool list stays the same
  for every site; `tools/macos/chrome.js` describes the pack format.
- `config/`: example settings.

## Requirements

On macOS (for Windows, see [below](#windows)):

- macOS 14 or later, Apple Silicon (MLX).
- Xcode command-line tools (Swift 5.10 or later).
- Rust (cargo).
- [uv](https://docs.astral.sh/uv/).
- A game controller that macOS supports (for example a Nintendo Switch Pro
  Controller).

## Install

```bash
git clone --recurse-submodules https://github.com/KrzaQ/kuterlapa.git
cd kuterlapa
make install
make run
```

In a clone without the submodule, `make build` fetches it first.

`make install` builds `~/Applications/Kuterlapa.app` (with the core
inside), links the `kuterlapa` command into `~/.local/bin`, installs
`kuterlapa-speech` with `uv tool`, and copies the example settings to
`~/.config/kuterlapa/` (only files that do not exist yet).

On first start macOS asks for two permissions:

- **Accessibility**, to type text and send keys.
- **Microphone**, for dictation.

macOS ties permissions to the app's code signature. With the default ad hoc
signature it forgets them after every rebuild. To keep them, sign with a
stable identity: see `Makefile.local.example`.

### Windows

Windows 10 or later, with Rust (cargo), the .NET 10 SDK, uv, GNU make
(for example `winget install ezwinports.make`) and the
WebView2 runtime, which comes with Edge. The same targets work: `make
install`, `make run`, `make stop`, `make logs`. They run
`shells/windows/kuterlapa.ps1`.

`make install` quits a running Kuterlapa, installs the app in
`%LOCALAPPDATA%\Programs\Kuterlapa` (the core in its `core\` folder: Windows
ignores case, so `kuterlapa.exe` next to `Kuterlapa.exe` would overwrite
it), copies the `kuterlapa` command into `~\.local\bin`, installs
`kuterlapa-speech` and `kuterlapa-embed` with `uv tool`, copies the tools
and the example settings, and starts Kuterlapa at login. Examples that
differ on Windows come from `config/windows/`: there the D-pad's left and
right move between virtual desktops (`ctrl+win+Left` and
`ctrl+win+Right`). A Kuterlapa that
ran before starts again. Windows needs no permissions for it, but it
keeps programs that run as administrator out of reach of programs that do
not.

The Chrome tools need Kuterlapa's Chrome extension, which Chrome lets
only the user install: once in each Chrome profile, open
`chrome://extensions`, turn on Developer mode, choose Load unpacked and
the folder `~\.local\share\kuterlapa\tools\chrome\extension`, then
turn on Allow user scripts in the extension's details (for site packs).
`make install` registers the extension's native host. Bookmark, history
and profile search and `chrome_open` work without the extension.

Speech and embeddings can run on another machine over SSH, for example on
a Mac: see `backend = "remote"` in `config/speech.toml.example` and
`config/embed.toml.example`. `"remote:cohere"` asks that machine for
Cohere Transcribe 2 while it dictates with Whisper itself; it loads each
model once for both.

## Settings

All in `~/.config/kuterlapa/`:

- `config.toml`: the language of the labels, the notes and the models' prompts (`language`: `"en"` or `"pl"`), and which speech and voice providers the core starts.
- `profiles.json`: model profiles (engine, model, effort) that L and ZL
  switch between. `"local": true` marks a model that runs on your own
  machines. Only such profiles get the tools marked `private = true`.
  The engine does not decide it: `pi` can also reach hosted models.
  `"shell": false` takes the shell away from a profile's model; by default
  it may run commands with its engine's own tool (Claude Code's `Bash`,
  pi's `bash`), which the engine's permission classifier judges.
- `tools/*.toml`: your own tools for the models. A session's own tools are
  in its `tools/` folder.
- `sites/<pack>/site.json`: your own site packs, in the format of
  `tools/shared/sites/`. A pack replaces a built-in one of the same folder
  name.
- `sessions/<name>/`: a session's `context.md` (what the model should
  know) and `session.toml` (`folder`: the project folder the model runs in).
- History of conversations and one-off commands:
  `~/.local/share/kuterlapa/kuterlapa.db` (SQLite). The same file keeps
  the token statistics (table `usage`): one row for each model in each
  request, with pi-censor's classifier calls apart. `kuterlapa stats
  [today|week|month|all]` prints them.
- `mapping.json`: button → action. A button can also have a double press
  (`"X double"`) and a hold (`"Y hold"`); only buttons that have them wait
  to tell the gestures apart. `"modes"` holds layers that change some
  buttons: one per application (`"apps"`: bundle ids, such as
  `com.googlecode.iterm2`, or on Windows program names, such as
  `WindowsTerminal`), and `"options"`. The `"mode"` action (L in the
  example) goes from the general mode to the layer of the application in
  front, then to the options, and back; the overlay says which mode is on,
  and the help shows the buttons of the current mode. `"LeftStick"` and `"RightStick"` take
  `"scroll"`, `"scroll-inverted"` or `"mouse"`. Use `"scroll-inverted"`
  when a tool such as Scroll Reverser flips mouse wheel events: it takes
  the stick for a mouse. An action is `"dictate"`, `"draft"`,
  `"chat"`, `"command"`, `"voice-toggle"`, `"recall"`, `"next-profile"`,
  `"help"`, `"sessions"`, `"view"`, `"usage"` (today's token statistics),
  `"claude-ask"` (answer the question of the Claude Code in iTerm's front
  tab, in the overlay, without a model),
  `"microphone"` (choose the microphone: the system's default input, or
  another one, kept until changed),
  `"narrator-voice"` (choose the narrator's voice from the clips in
  `voices`),
  `"speech-backend"` (choose what recognizes speech: Whisper or Cohere
  Transcribe 2; it stays in `speech.toml`),
  `"speech-private"` (private mode on or off: speech is recognized, but
  recordings and their text are not saved),
  `"previous-profile"`, `"mode"`, `"lock"` (lock the controller: only this action works and the sticks move nothing, until it runs again; Share hold in the example), `"click"`, `"double-click"`, `"right-click"`, a key combination
  (`"Return"`, `"ctrl+Left"`), `"speech:toggle"`, `"erase-dictation|Escape"`
  (erase the text of the last dictation; during a dictation, only end it;
  otherwise press Escape),
  `"finish-dictation|Return"` (end the dictation, wait for its last words,
  then press Enter), or `"cmd:<shell command>"`. The app reads the file again when it changes.
- `submit.json`: a key to press after a draft is typed, per application
  (bundle id), for example `{"com.tinyspeck.slackmacgap": "Return"}`.
  By default a draft is only typed, never sent.
- `speech.toml`: the recognition backend (Whisper, or Cohere Transcribe 2
  with `backend = "cohere"`), Whisper model, language (empty: Whisper
  detects it), the first sentence of its context, microphone. The example
  shows Polish settings. Cohere takes no context or dictionary: only
  `replacements.txt` applies to it.
- `dictionary.txt`: words that Whisper should recognize (project and host
  names, tools). Most important first; Whisper reads about 200 tokens.
- `replacements.txt`: fixes after recognition, `wrong => right`.
- A session can have its own `dictionary.txt` and `replacements.txt` in
  `sessions/<name>/`; they come before the global ones.
- `hallucinations/<language>.txt`: more phrases that Whisper invents on
  silence (built in: Polish and English).

## License

Licensed under either of

- Apache License, Version 2.0 ([LICENSE-APACHE](LICENSE-APACHE)), or
- MIT license ([LICENSE-MIT](LICENSE-MIT)),

at your option.

Unless you explicitly state otherwise, any contribution intentionally
submitted for inclusion in this work, as defined in the Apache-2.0 license,
shall be dual licensed as above, without any additional terms or
conditions.

## Credits

Written by krzaq together with Claude (Anthropic), through Claude Code. Claude designed and wrote most of the code from spoken instructions,
which is how this project is meant to be used.
