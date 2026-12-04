//! Where Kuterlapa keeps its files. Follows the XDG base directory layout:
//!   config  ~/.config/kuterlapa         settings the user edits
//!   data    ~/.local/share/kuterlapa    recordings, history
//!   state   ~/.local/state/kuterlapa    sockets

use std::env;
use std::path::PathBuf;

/// The home folder. Windows sets USERPROFILE, and HOME only in some
/// shells (Git Bash).
pub fn home() -> PathBuf {
    let home = env::var_os("HOME").filter(|h| !h.is_empty());
    PathBuf::from(home.or_else(|| env::var_os("USERPROFILE")).unwrap_or_default())
}

fn base(variable: &str, fallback: &str) -> PathBuf {
    match env::var_os(variable) {
        Some(v) if !v.is_empty() => PathBuf::from(v),
        // Part by part, so that Windows paths get backslashes throughout.
        _ => fallback.split('/').fold(home(), |path, part| path.join(part)),
    }
    .join("kuterlapa")
}

pub fn config_dir() -> PathBuf {
    base("XDG_CONFIG_HOME", ".config")
}

pub fn data_dir() -> PathBuf {
    base("XDG_DATA_HOME", ".local/share")
}

pub fn state_dir() -> PathBuf {
    base("XDG_STATE_HOME", ".local/state")
}

/// The core's socket: buttons, dictated text, requests from the CLI.
pub fn core_socket() -> PathBuf {
    state_dir().join("core.sock")
}

/// The platform shell's socket: it types text and presses keys.
pub fn shell_socket() -> PathBuf {
    state_dir().join("shell.sock")
}

/// The speech provider's socket: start and stop recording.
pub fn speech_socket() -> PathBuf {
    state_dir().join("speech.sock")
}

/// The voice provider's socket: read text aloud.
pub fn voice_socket() -> PathBuf {
    state_dir().join("voice.sock")
}

/// The embedding provider's socket: vectors for search by meaning.
pub fn embed_socket() -> PathBuf {
    state_dir().join("embed.sock")
}

/// Expands a leading "~/" in a path from a settings file.
pub fn expand(path: &str) -> PathBuf {
    match path.strip_prefix("~/") {
        Some(rest) => home().join(rest),
        None => PathBuf::from(path),
    }
}

/// A program from a settings file. On Windows a program file ends in
/// `.exe`, which the settings may leave out, so that the same
/// `~/.local/bin/kuterlapa-speech` works on every system.
pub fn program(path: &str) -> PathBuf {
    let program = expand(path);
    if cfg!(windows) && !program.exists() && program.extension().is_none() {
        let exe = program.with_extension("exe");
        if exe.exists() {
            return exe;
        }
    }
    program
}
