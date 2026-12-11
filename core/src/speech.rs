//! The speech provider: speech recognition (docs/protocol.md). Whisper is
//! one choice among several.

use crate::{approvals, paths, provider, socket};
use lejce::{Answer, Question};
use serde::Deserialize;
use std::time::Duration;

pub fn supervise(command: Vec<String>) {
    provider::supervise("speech", command);
}

/// Whether private mode is on: the speech provider then saves no
/// recording or its text (its "private" request; the state file it keeps).
pub fn private() -> bool {
    std::fs::read_to_string(paths::state_dir().join("speech-private")).is_ok_and(|s| s.trim() == "on")
}

/// Turns private mode on or off ("on", "off", "toggle"). Returns a note for
/// the user, or an error.
pub fn set_private(how: &str) -> Result<bool, String> {
    match send(&format!("private {how}")).as_str() {
        "on" => Ok(true),
        "off" => Ok(false),
        other => Err(other.to_string()),
    }
}

/// The note when private mode changes.
pub fn private_note(on: bool) -> &'static str {
    if on {
        crate::ui::tr("Tryb prywatny: nagrania nie są zapisywane", "Private mode: recordings are not saved")
    } else {
        crate::ui::tr("Tryb prywatny wyłączony: nagrania znów są zapisywane", "Private mode off: recordings are saved again")
    }
}

/// "Słucham…", with the microphone when the user chose one (then the
/// system's default input is not what records), and a lock in private mode.
pub fn listening() -> String {
    let mut text = crate::ui::tr("Słucham…", "Listening…").to_string();
    if private() {
        text.push_str(crate::ui::tr(" · 🔒 prywatnie", " · 🔒 private"));
    }
    if let Some(name) = crate::microphone::chosen() {
        text.push_str(&format!(" · 🎙 {name}"));
    }
    text
}

/// Sends a request ("toggle", "cancel", "finish", "status").
pub fn send(request: &str) -> String {
    provider::send("speech", &paths::speech_socket(), request)
}

#[derive(Deserialize)]
struct Backends {
    active: String,
    available: Vec<String>,
}

fn backends() -> Result<Backends, String> {
    let answer = send("backends");
    serde_json::from_str(&answer).map_err(|_| answer)
}

/// What a backend is, for the user. "remote:<name>" is a backend of
/// another machine, reached over SSH (providers/speech/backends/remote.py).
fn describe(name: &str) -> String {
    match name {
        "mlx" => "Whisper (MLX)".into(),
        "faster-whisper" => "Whisper (faster-whisper)".into(),
        "cohere" => "Cohere Transcribe 2".into(),
        "remote" => crate::ui::tr("zdalny, jak chce tamta maszyna", "remote, as the other machine chooses").into(),
        other => match other.strip_prefix("remote:") {
            Some(remote) => format!("{}, {}", describe(remote), crate::ui::tr("zdalnie", "remote")),
            None => other.into(),
        },
    }
}

/// The recognition backends, with the active one marked, for the model.
pub fn backend_list() -> String {
    match backends() {
        Ok(b) => b
            .available
            .iter()
            .map(|n| format!("{n}: {}{}", describe(n), if *n == b.active { " (active)" } else { "" }))
            .collect::<Vec<_>>()
            .join("\n"),
        Err(e) => format!("error: {e}"),
    }
}

/// Recognizes with backend `name` from now on; the provider keeps it in
/// speech.toml. Loading a model the first time takes seconds. Returns "ok"
/// or an error.
pub fn set_backend(name: &str) -> String {
    match socket::request_waiting(&paths::speech_socket(), &format!("backend {name}"), Duration::from_secs(180)) {
        Ok(answer) => answer,
        Err(e) => format!("error: speech provider: {e}"),
    }
}

/// Asks which backend recognizes speech, with the d-pad, and switches to
/// it. Returns a note for the overlay.
pub fn choose_backend(restore: impl Fn()) -> String {
    let b = match backends() {
        Ok(b) => b,
        Err(e) if crate::ui::polish() => return format!("Nie mam listy rozpoznawania mowy: {e}"),
        Err(e) => return format!("I have no list of speech recognizers: {e}"),
    };
    let names: Vec<&String> = b.available.iter().take(approvals::MAX_OPTIONS).collect();
    let options = names
        .iter()
        .map(|n| format!("{}{}", describe(n), if **n == b.active { " ✓" } else { "" }))
        .collect();
    let question = Question {
        tool: None,
        text: crate::ui::tr("Czym rozpoznawać mowę?", "What recognizes speech?").into(),
        detail: String::new(),
        options,
        multiple: false,
    };
    let start = names.iter().position(|n| **n == b.active).unwrap_or(0);
    let title = crate::ui::tr("Rozpoznawanie mowy", "Speech recognition");
    match approvals::show_marked(title, &question, start, restore) {
        Some(Answer::Chose(picked)) => {
            let Some(name) = picked.first().and_then(|&i| names.get(i)) else { return String::new() };
            if **name == b.active {
                return format!("{title}: {}", describe(name));
            }
            crate::shell::toast(
                &format!("{} {}…", crate::ui::tr("Ładuję", "Loading"), describe(name)),
                "waveform",
                3.0,
            );
            match set_backend(name) {
                answer if answer == "ok" => format!("{title}: {}", describe(name)),
                answer if crate::ui::polish() => format!("Nie zmieniłem rozpoznawania mowy: {answer}"),
                answer => format!("I did not change speech recognition: {answer}"),
            }
        }
        Some(_) => String::new(),
        None => crate::ui::tr("Najpierw odpowiedz na pytanie, które czeka", "First answer the question that waits").into(),
    }
}
