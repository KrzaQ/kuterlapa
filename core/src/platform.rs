//! What differs between systems outside the shell process: how to run a
//! command line, where deleted things go, where user programs live.

use crate::paths;
use std::path::{Path, PathBuf};
use std::process::Command;

/// A command that runs `line` with the system's shell: `/bin/sh -c` on
/// Unix, `cmd /C` on Windows. On Unix, `args` reach the line as `$1`,
/// `$2`… cmd has no such parameters. On Windows they follow the line as
/// extra words.
pub fn shell(line: &str, args: &[&str]) -> Command {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        let mut whole = line.to_string();
        for arg in args {
            whole.push(' ');
            whole.push_str(&quote_cmd(arg));
        }
        let mut command = Command::new("cmd");
        // cmd parses its own command line, not the C runtime's quoting
        // that `arg` applies, so the line goes through unchanged.
        command.arg("/C").raw_arg(whole);
        command
    }
    #[cfg(not(windows))]
    {
        let mut command = Command::new("/bin/sh");
        if args.is_empty() {
            command.arg("-c").arg(line);
        } else {
            let positional: Vec<String> = (1..=args.len()).map(|n| format!("\"${n}\"")).collect();
            command.arg("-c").arg(format!("{line} {}", positional.join(" "))).arg("sh").args(args);
        }
        command
    }
}

/// A word for cmd: in double quotes when it has spaces or cmd's special
/// characters. Arguments here are event names and such, never user text.
#[cfg(windows)]
fn quote_cmd(word: &str) -> String {
    if !word.is_empty() && word.chars().all(|c| c.is_ascii_alphanumeric() || "-_.:/\\=".contains(c)) {
        word.to_string()
    } else {
        format!("\"{}\"", word.replace('"', ""))
    }
}

/// Where a deleted session goes, so that it can still be brought back:
/// the Trash on macOS. Windows' Recycle Bin needs the shell's file API,
/// so there it is a folder in Kuterlapa's data.
pub fn trash_dir() -> PathBuf {
    if cfg!(windows) {
        paths::data_dir().join("trash")
    } else {
        paths::home().join(".Trash")
    }
}

/// Text for the models with this system's names. The prompts and tool
/// descriptions name macOS's terminal and scripting; on Windows the same
/// rules hold for Windows Terminal (the terminal_* tools) and PowerShell.
/// Longer names first, and the Polish genitive ("iTerma") before "iTerm".
pub fn names(text: &str) -> String {
    if !cfg!(windows) {
        return text.to_string();
    }
    [
        ("iterm_", "terminal_"),
        ("iTerma", "Windows Terminala"),
        ("iTerm2", "Windows Terminal"),
        ("iTerm", "Windows Terminal"),
        ("AppleScriptu", "PowerShella"),
        ("AppleScript", "PowerShell"),
    ]
    .iter()
    .fold(text.to_string(), |t, (mac, windows)| t.replace(mac, windows))
}

/// A command that runs one of the models' Python tool scripts. macOS has
/// python3. Windows has no python3 on the PATH, and the scripts there
/// name their packages (comtypes) for uv, which Kuterlapa needs anyway.
pub fn python_script(script: &Path) -> Command {
    if cfg!(windows) {
        let mut command = Command::new("uv");
        command.args(["run", "--quiet", "--script"]).arg(script);
        command
    } else {
        let mut command = Command::new("python3");
        command.arg(script);
        command
    }
}

/// Folders where engines (claude, pi) and their tools (node) usually live,
/// for a core started with a short PATH: by Finder, or by a Windows app.
pub fn program_dirs() -> Vec<PathBuf> {
    let home = paths::home();
    if cfg!(windows) {
        let mut dirs = vec![home.join(".local").join("bin"), home.join(".cargo").join("bin")];
        if let Some(appdata) = std::env::var_os("APPDATA") {
            dirs.push(PathBuf::from(appdata).join("npm"));
        }
        dirs
    } else {
        vec![home.join(".local/bin"), "/opt/homebrew/bin".into(), "/usr/local/bin".into()]
    }
}
