//! The core service: turns buttons and dictated text into actions.

use crate::approvals;
use crate::chat::{Chat, Mode};
use crate::help;
use crate::config::Config;
use crate::draft::Draft;
use crate::gestures::Recognizer;
use crate::hooks::{self, Flag};
use crate::mapping::{Action, Mapping};
use crate::profiles::Current;
use crate::store::Store;
use crate::{paths, sessions, shell, socket, speech, view, voice};
use anyhow::Result;
use serde_json::json;
use std::io::Read;
use std::process::Stdio;
use std::sync::{Arc, Mutex, OnceLock};
use std::thread;

struct State {
    mapping: Mutex<Mapping>,
    /// Text that dictation typed since the last other action. Erasing it
    /// is right only while the cursor stays at its end, so any other action
    /// forgets it.
    dictated: Mutex<String>,
    draft: Arc<Draft>,
    chat: Arc<Chat>,
    profiles: Arc<Current>,
    gestures: OnceLock<Arc<Recognizer>>,
    /// While the help shows: its number, so an old timer does not hide a
    /// newer help.
    help: Mutex<Option<u64>>,
    /// The controller is locked: only the lock action works, and the
    /// sticks do nothing, so it can be carried or bumped.
    locked: std::sync::atomic::AtomicBool,
    /// The last button press or stick move, to lock an idle controller.
    last_used: Mutex<std::time::Instant>,
    /// When a locked controller last said so, so that a burst of presses
    /// shows one notice.
    locked_notice: Mutex<Option<std::time::Instant>>,
}

pub fn run(config: Config) -> Result<()> {
    exit_when_stdin_closes();
    extend_path();
    hooks::start(config.hooks.commands);
    speech::supervise(config.speech.command);
    voice::supervise(config.voice.command);
    crate::embed::supervise(config.embed.command);
    let store = Arc::new(Store::open()?);
    view::init(Arc::clone(&store));
    crate::usage::init(Arc::clone(&store));
    let profiles = Arc::new(Current::new());
    let state = Arc::new(State {
        mapping: Mutex::new(Mapping::new()),
        dictated: Mutex::new(String::new()),
        draft: Arc::new(Draft::new(Arc::clone(&profiles))),
        chat: Arc::new(Chat::new(Arc::clone(&profiles), store)),
        profiles,
        gestures: OnceLock::new(),
        help: Mutex::new(None),
        locked: std::sync::atomic::AtomicBool::new(false),
        last_used: Mutex::new(std::time::Instant::now()),
        locked_notice: Mutex::new(None),
    });
    let for_gestures = Arc::clone(&state);
    let _ = state.gestures.set(Recognizer::new(move |button, gesture| {
        let key = gesture.key(button);
        let answer = act(&for_gestures, &key);
        if answer != "ok" {
            eprintln!("{key}: {answer}");
        }
    }));
    state.mapping.lock().unwrap().reload_if_changed();
    send_sticks(&state);
    lock_when_idle(&state, config.controller.lock_after);
    // The overlay keeps the size the user asked for (computer_zoom).
    shell::send(&format!("overlay-scale {}", crate::computer::overlay_scale()));
    socket::serve(&paths::core_socket(), move |line| handle(&state, line))
}

/// Tell the platform shell what the analog sticks do. The shell moves the
/// pointer and scrolls by itself: it has to update many times a second.
fn send_sticks(state: &State) {
    // Locked: no roles, so the sticks move nothing.
    let sticks = if state.locked.load(std::sync::atomic::Ordering::Relaxed) {
        Default::default()
    } else {
        state.mapping.lock().unwrap().sticks().clone()
    };
    let answer = shell::send(&format!("sticks {}", json!(sticks)));
    if answer != "ok" {
        eprintln!("sticks: {answer}");
    }
}

/// The platform shell starts the core with a pipe on stdin. When the shell
/// exits, the pipe closes, and the core exits with it instead of lingering.
/// Started from a terminal, stdin is the terminal, and Ctrl+D ends the core.
fn exit_when_stdin_closes() {
    thread::spawn(|| {
        let mut buffer = [0u8; 64];
        let mut stdin = std::io::stdin();
        while matches!(stdin.read(&mut buffer), Ok(n) if n > 0) {}
        eprintln!("stdin closed, exiting");
        std::process::exit(0);
    });
}

/// An app started from Finder or by `open` gets a short PATH. Engines
/// (claude, pi) and their tools (node) live in the usual user places.
fn extend_path() {
    let mut dirs = crate::platform::program_dirs();
    if let Some(path) = std::env::var_os("PATH") {
        dirs.extend(std::env::split_paths(&path));
    }
    if let Ok(joined) = std::env::join_paths(dirs) {
        std::env::set_var("PATH", joined);
    }
}

// No lock is held while the core waits for the speech provider: the
// provider sends "dictate" requests back while it finishes, and those need
// the dictation buffer.

fn handle(state: &Arc<State>, line: &str) -> String {
    let (verb, argument) = line.split_once(' ').unwrap_or((line, ""));
    match verb {
        // A whole press, without gestures (the CLI uses it: `kuterlapa
        // press A`, or "kuterlapa press X double").
        "button" => act(state, argument),
        // The app's sticks moved: the controller is in use.
        "active" => {
            *state.last_used.lock().unwrap() = std::time::Instant::now();
            "ok".into()
        }
        "press" | "release" => {
            if verb == "press" {
                *state.last_used.lock().unwrap() = std::time::Instant::now();
            }
            let (has, changed) = {
                let mut mapping = state.mapping.lock().unwrap();
                let changed = mapping.reload_if_changed();
                // The application mode follows the window in front.
                if verb == "press" && mapping.mode() == crate::mapping::Mode::App {
                    mapping.set_front(&shell::frontmost());
                }
                (mapping.has(argument), changed)
            };
            if changed {
                send_sticks(state);
            }
            let gestures = state.gestures.get().expect("set at start");
            if verb == "press" {
                gestures.press(argument, has);
            } else {
                gestures.release(argument, has);
            }
            "ok".into()
        }
        "dictate" if state.draft.takes_dictation() => {
            state.draft.dictated(argument);
            "ok".into()
        }
        "dictate" if state.chat.takes_dictation() => {
            state.chat.dictated(argument);
            "ok".into()
        }
        "dictate" => {
            let answer = shell::type_text(argument);
            if answer == "ok" {
                state.dictated.lock().unwrap().push_str(argument);
            }
            answer
        }
        // A provider reports its state: "state listening on",
        // "state speaking off".
        "state" => {
            let (name, value) = argument.split_once(' ').unwrap_or((argument, ""));
            match (Flag::from_name(name), value) {
                (Some(flag), "on") => hooks::set(flag, true),
                (Some(flag), "off") => hooks::set(flag, false),
                _ => return format!("error: bad state {argument:?}"),
            }
            "ok".into()
        }
        // The MCP server asks before a tool with confirm = true. The answer
        // waits for the A or B button.
        "approve" => approvals::ask(argument, || state.chat.refresh()),
        // The speech provider counts down a pause in a chat message, and
        // finishes the message when the pause is long enough.
        "countdown" => {
            state.chat.countdown(argument.parse::<f64>().ok());
            "ok".into()
        }
        "auto-finish" => {
            // Sending waits for the model, and the provider must not wait.
            let chat = Arc::clone(&state.chat);
            thread::spawn(move || {
                chat.finish();
            });
            "ok".into()
        }
        // A typed chat message, for tests: it answers once the model has.
        "ask" => {
            state.chat.ask_text(argument);
            "ok".into()
        }
        // A model opens the chat view at a message it found.
        "view-open" => match argument.trim().parse::<i64>() {
            Ok(id) if view::open_at(id) => "ok".into(),
            _ => format!("error: no message {argument}"),
        },
        // A model asks to show a panel ("panel sessions").
        "panel" => match argument {
            "sessions" => {
                show_panel(state, &sessions::panel());
                "ok".into()
            }
            // "usage" or "usage week".
            usage if usage.split_whitespace().next() == Some("usage") => {
                match crate::usage::Period::parse(usage.split_whitespace().nth(1).unwrap_or("")) {
                    Ok(period) => {
                        show_panel(state, &crate::usage::panel(period));
                        "ok".into()
                    }
                    Err(e) => format!("error: {e}"),
                }
            }
            other => format!("error: no panel {other}"),
        },
        // A tool's short note in the overlay.
        "note" => {
            state.chat.note(argument);
            "ok".into()
        }
        "speech" => speech::send(argument),
        "say" => voice::send(&format!("say {argument}")),
        "voice" => voice::send(argument),
        "type" => {
            forget_dictation(state);
            shell::type_text(argument)
        }
        "key" => {
            forget_dictation(state);
            shell::key(argument)
        }
        "status" => format!("shell: {}", shell::send("status")),
        _ => format!("error: unknown request {verb}"),
    }
}

fn forget_dictation(state: &State) {
    state.dictated.lock().unwrap().clear();
}

/// Runs the action for a key such as "X" or "X double".
fn act(state: &Arc<State>, button: &str) -> String {
    let action = state.mapping.lock().unwrap().action(button);
    // Locked: any button but the lock says so, mapped or not.
    if state.locked.load(std::sync::atomic::Ordering::Relaxed) && action != Some(Action::Lock) {
        eprintln!("{button}: locked");
        // Say why nothing happens, once for a burst of presses.
        let mut last = state.locked_notice.lock().unwrap();
        if last.is_none_or(|t| t.elapsed() > std::time::Duration::from_secs(3)) {
            *last = Some(std::time::Instant::now());
            shell::toast(
                crate::ui::tr("Pad jest zablokowany · przytrzymaj Share, żeby odblokować", "The controller is locked · hold Share to unlock"),
                "lock.fill",
                2.5,
            );
        }
        return "ok".into();
    }
    let Some(action) = action else {
        eprintln!("{button}: no mapping");
        return "ok".into();
    };
    eprintln!("{button}: {action:?}");
    // A recording is about to start: with automatic sessions, the window in
    // front picks the session first, so the right context and dictionary
    // are used.
    if matches!(action, Action::Dictate | Action::Draft | Action::Chat | Action::Command1) {
        if let Some((old, new)) = sessions::follow_window() {
            eprintln!("session: {old} -> {new} (from the window in front)");
            state.chat.session_changed(&old, &new);
        }
        write_speech_context(state);
    }
    match action {
        // A question about a tool waits: A says yes, B says no.
        Action::FinishDictation { .. } if approvals::answer(true) => "ok".into(),
        Action::EraseDictation { .. } if approvals::answer(false) => "ok".into(),
        // A model's question with options waits: up and down move the mark.
        _ if button == "Up" && approvals::move_mark(-1) => "ok".into(),
        _ if button == "Down" && approvals::move_mark(1) => "ok".into(),
        // While the chat view is open, the d-pad and B work in it.
        _ if view::is_open() && matches!(button, "Up" | "Down" | "Left" | "Right" | "B") => {
            match button {
                "Up" => view::scroll("page-up"),
                "Down" => view::scroll("page-down"),
                "Left" => view::step(-1),
                "Right" => view::step(1),
                _ => view::close(),
            }
            "ok".into()
        }
        Action::View => {
            hide_help(state);
            view::toggle();
            "ok".into()
        }
        Action::Help => {
            if !hide_help(state) {
                let overlay = help::overlay(&mut state.mapping.lock().unwrap());
                show_panel(state, &overlay);
            }
            "ok".into()
        }
        Action::Lock => {
            let locked = !state.locked.load(std::sync::atomic::Ordering::Relaxed);
            set_locked(state, locked, None);
            "ok".into()
        }
        Action::Mode => {
            let note = {
                let mut mapping = state.mapping.lock().unwrap();
                let mode = mapping.next_mode();
                if mode == crate::mapping::Mode::App {
                    mapping.set_front(&shell::frontmost());
                }
                mode_note(mode, mapping.app_layer())
            };
            eprintln!("mode: {note}");
            shell::toast(&note, "gamecontroller.fill", 2.0);
            "ok".into()
        }
        Action::NarratorVoice => {
            // The question waits for the d-pad and A, so it runs on its own.
            in_background(state, |state| {
                let note = voice::choose_in_overlay(|| state.chat.refresh());
                if !note.is_empty() {
                    shell::toast(&note, "speaker.wave.2.fill", 2.5);
                }
            });
            "ok".into()
        }
        Action::Microphone => {
            // The question waits for the d-pad and A, so it runs on its own.
            in_background(state, |state| {
                let note = crate::microphone::choose(|| state.chat.refresh());
                if !note.is_empty() {
                    shell::toast(&note, "mic.fill", 2.5);
                }
            });
            "ok".into()
        }
        Action::SpeechPrivate => {
            match crate::speech::set_private("toggle") {
                Ok(on) => shell::toast(crate::speech::private_note(on), if on { "lock.fill" } else { "lock.open" }, 2.5),
                Err(e) => shell::toast(&format!("{}: {e}", crate::ui::tr("Tryb prywatny", "Private mode")), "exclamationmark.triangle", 3.0),
            }
            "ok".into()
        }
        Action::SpeechBackend => {
            // The question waits for the d-pad and A, so it runs on its own.
            in_background(state, |state| {
                let note = crate::speech::choose_backend(|| state.chat.refresh());
                if !note.is_empty() {
                    shell::toast(&note, "waveform", 2.5);
                }
            });
            "ok".into()
        }
        Action::Sessions => {
            if !hide_help(state) {
                show_panel(state, &sessions::panel());
            }
            "ok".into()
        }
        Action::ClaudeAsk => {
            // The tool shows the questions itself; it may wait long for
            // the user, so it runs on its own.
            let script = paths::data_dir().join("tools").join("tmux.py");
            match crate::platform::python_script(&script).arg("ask-front").stdin(Stdio::null()).spawn() {
                Ok(mut child) => {
                    thread::spawn(move || {
                        let _ = child.wait();
                    });
                }
                Err(e) => eprintln!("claude-ask: {e}"),
            }
            "ok".into()
        }
        Action::Usage => {
            if !hide_help(state) {
                show_panel(state, &crate::usage::panel(crate::usage::Period::Today));
            }
            "ok".into()
        }
        Action::EraseDictation { .. } if hide_help(state) => "ok".into(),
        // Pressed while the draft records: end it now, edit in the
        // background, so B can still discard while the model works.
        Action::Dictate if state.draft.takes_dictation() => {
            if let Some((before, instruction)) = state.draft.finish_recording() {
                in_background(state, move |state| state.draft.edit(before, instruction));
            }
            "ok".into()
        }
        Action::Dictate if state.draft.active() => {
            state.draft.button();
            "ok".into()
        }
        // Dictation into a field while a chat message records would mix
        // the two: the chat keeps the microphone.
        Action::Dictate if state.chat.takes_dictation() => "ok".into(),
        Action::Dictate => {
            // Typing into an application now: the conversation steps aside
            // (ZR brings it back), and the narrator stops, so the
            // microphone does not hear it. A question about a tool stays.
            if !approvals::pending() {
                state.chat.dismiss();
            }
            speech::send("toggle")
        }
        Action::Mouse(what) => {
            forget_dictation(state);
            shell::send(&format!("mouse {what}"))
        }
        Action::Key(combo) => {
            forget_dictation(state);
            shell::key(&combo)
        }
        Action::Speech(request) => speech::send(&request),
        Action::Command(command) => {
            forget_dictation(state);
            run_command(&command);
            "ok".into()
        }
        Action::Draft => {
            forget_dictation(state);
            state.draft.button();
            "ok".into()
        }
        Action::NextProfile | Action::PreviousProfile => {
            let step = if action == Action::NextProfile { 1 } else { -1 };
            let name = state.profiles.step(step).name;
            eprintln!("profile: {name}");
            if state.draft.active() {
                state.draft.profile_changed(&name);
            } else {
                state.chat.profile_changed(&name);
            }
            "ok".into()
        }
        // A dictation for the draft or the chat already runs: the chat
        // buttons do not start a second one.
        Action::Chat | Action::Command1 if state.draft.takes_dictation() => "ok".into(),
        // Pressed again while the chat records: stop and send it.
        Action::Chat | Action::Command1 if state.chat.takes_dictation() => {
            send_chat(state);
            "ok".into()
        }
        Action::Chat => {
            forget_dictation(state);
            state.chat.button(Mode::Conversation);
            "ok".into()
        }
        Action::Command1 => {
            forget_dictation(state);
            state.chat.button(Mode::Command);
            "ok".into()
        }
        Action::VoiceToggle => {
            state.chat.toggle_voice();
            "ok".into()
        }
        Action::Recall => {
            state.chat.recall();
            "ok".into()
        }
        Action::NewConversation => {
            state.chat.new_conversation();
            "ok".into()
        }
        Action::VoiceStop => {
            hooks::event("silence");
            voice::send("stop")
        }
        Action::EraseDictation { .. } if state.draft.active() => {
            state.draft.discard();
            "ok".into()
        }
        Action::FinishDictation { .. } if state.draft.active() => {
            in_background(state, |state| {
                let answer = state.draft.send();
                if answer != "ok" {
                    eprintln!("draft: {answer}");
                }
            });
            "ok".into()
        }
        Action::EraseDictation { .. } if state.chat.active() => {
            state.chat.close();
            "ok".into()
        }
        Action::FinishDictation { .. } if state.chat.takes_dictation() => {
            send_chat(state);
            "ok".into()
        }
        // While the overlay shows something (a panel, an answer, the model at
        // work) or the chat view is open, A stays with Kuterlapa: it must not
        // press Enter in the window under it.
        Action::FinishDictation { .. } if hide_help(state) => "ok".into(),
        Action::FinishDictation { .. } if state.chat.active() || view::is_open() => "ok".into(),
        Action::EraseDictation { fallback } => {
            // B during a dictation only ends it: with nothing typed yet, the
            // fallback (Escape) would reach the window under it.
            let recording = speech::send("status") == "recording";
            speech::send("cancel");
            let count = std::mem::take(&mut *state.dictated.lock().unwrap()).chars().count();
            if count > 0 {
                shell::erase(count)
            } else if recording {
                "ok".into()
            } else if let Some(key) = fallback {
                shell::key(&key)
            } else {
                "ok".into()
            }
        }
        Action::FinishDictation { then } => {
            let finished = speech::send("finish");
            if finished.starts_with("error") {
                eprintln!("{button}: {finished}");
            }
            forget_dictation(state);
            match then {
                Some(key) => shell::key(&key),
                None => "ok".into(),
            }
        }
    }
}

/// How long the help stays without a button.
const HELP_TIME: std::time::Duration = std::time::Duration::from_secs(30);

/// Shows a panel (the help, the recent sessions) until B, the same button,
/// or HELP_TIME.
fn show_panel(state: &Arc<State>, overlay: &serde_json::Value) {
    static NEXT: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(1);
    let number = NEXT.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    *state.help.lock().unwrap() = Some(number);
    help::PANEL.store(true, std::sync::atomic::Ordering::Relaxed);
    shell::overlay(overlay);
    let state = Arc::clone(state);
    thread::spawn(move || {
        thread::sleep(HELP_TIME);
        if *state.help.lock().unwrap() == Some(number) {
            hide_help(&state);
        }
    });
}

/// Hides the help and shows what was there before. Returns false if the
/// help was not showing.
/// Ends the chat's recording now, so the next button sees it ended, and
/// asks the model in the background.
fn send_chat(state: &Arc<State>) {
    let question = state.chat.stop_recording();
    in_background(state, move |state| state.chat.send(&question));
}

/// Runs a button's work that may wait for a model in its own thread. The
/// app sends the buttons one at a time and waits for each answer: a button
/// that waited for the model would hold back every later one, also the A
/// or B that answers a question during that work.
fn in_background(state: &Arc<State>, work: impl FnOnce(&State) + Send + 'static) {
    let state = Arc::clone(state);
    thread::spawn(move || work(&state));
}

fn hide_help(state: &State) -> bool {
    if state.help.lock().unwrap().take().is_none() {
        return false;
    }
    help::PANEL.store(false, std::sync::atomic::Ordering::Relaxed);
    if state.draft.active() {
        state.draft.refresh();
    } else {
        state.chat.refresh();
    }
    true
}

/// What the user is likely to talk about, for the speech provider: it puts
/// dictionary words and names found here first in Whisper's context.
fn write_speech_context(state: &State) {
    let session = sessions::current();
    let window = sessions::front_window()
        .map(|(_, app, title)| format!("{app} — {title}"))
        .unwrap_or_default();
    let about: String = session.context.chars().take(400).collect();
    let text = if crate::ui::polish() {
        format!("Okno: {window}\nSesja: {}: {about}\nOstatnio:\n{}\n", session.label, state.chat.recent_text())
    } else {
        format!("Window: {window}\nSession: {}: {about}\nRecently:\n{}\n", session.label, state.chat.recent_text())
    };
    let _ = std::fs::write(paths::state_dir().join("speech-context.txt"), text);
}

fn run_command(command: &str) {
    let result = crate::platform::shell(command, &[]).stdin(Stdio::null()).spawn();
    if let Err(e) = result {
        eprintln!("cannot run {command:?}: {e}");
    }
}

/// The note for the overlay when the mode changes.
fn mode_note(mode: crate::mapping::Mode, app: Option<&str>) -> String {
    use crate::mapping::Mode;
    use crate::ui::{polish, tr};
    match (mode, app) {
        (Mode::General, _) => tr("Tryb: ogólny", "Mode: general").into(),
        (Mode::App, Some(name)) => {
            if polish() {
                format!("Tryb: aplikacja · {name}")
            } else {
                format!("Mode: application · {name}")
            }
        }
        (Mode::App, None) => tr(
            "Tryb: aplikacja · ta aplikacja nie ma własnych przycisków",
            "Mode: application · this application has no buttons of its own",
        )
        .into(),
        (Mode::Options, _) => tr("Tryb: opcje", "Mode: options").into(),
    }
}

/// Locks or unlocks the controller and says so. `idle`: it locked itself
/// after this many minutes without use.
fn set_locked(state: &State, locked: bool, idle: Option<u64>) {
    use crate::ui::{polish, tr};
    state.locked.store(locked, std::sync::atomic::Ordering::Relaxed);
    send_sticks(state);
    eprintln!("controller {}", if locked { "locked" } else { "unlocked" });
    if !locked {
        shell::toast(tr("Pad odblokowany", "Controller unlocked"), "lock.open.fill", 2.0);
        return;
    }
    let text = match idle {
        Some(minutes) if polish() => format!("Pad zablokował się po {minutes} min bez użycia · przytrzymaj Share, żeby odblokować"),
        Some(minutes) => format!("The controller locked itself after {minutes} min unused · hold Share to unlock"),
        None => tr("Pad zablokowany · przytrzymaj Share, żeby odblokować", "Controller locked · hold Share to unlock").into(),
    };
    shell::toast(&text, "lock.fill", 3.0);
}

/// Locks the controller after `seconds` without a press or a stick move,
/// so that carrying it or bumping it later does nothing; 0 never does.
/// Not while speech is recording: a dictation can run long without a
/// press, and its stop button must keep working.
fn lock_when_idle(state: &Arc<State>, seconds: u64) {
    if seconds == 0 {
        return;
    }
    let state = Arc::clone(state);
    thread::spawn(move || loop {
        thread::sleep(std::time::Duration::from_secs(5));
        if state.locked.load(std::sync::atomic::Ordering::Relaxed) {
            continue;
        }
        let idle = state.last_used.lock().unwrap().elapsed();
        if idle.as_secs() < seconds || speech::send("status") == "recording" {
            continue;
        }
        set_locked(&state, true, Some(seconds.div_ceil(60)));
    });
}
