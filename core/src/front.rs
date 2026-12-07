//! What the user sees now: the application in front and what it shows.
//!
//! The chat adds this to every message, so the model knows where a command
//! without a place ("do a compact", "close it") belongs, and notices when
//! the user has moved somewhere else since the previous message.
//!
//! The shell reports the application and its window's title. A tool pack
//! may add `front.py` to its folder: it gets the bundle id and prints one
//! line about what the application shows (the tab, the tmux pane behind
//! it), or nothing.

use crate::{paths, platform, sessions};
use std::io::Read;
use std::process::Stdio;
use std::thread;
use std::time::{Duration, Instant};

/// How long `front.py` may take: over SSH, tmux answers in about a second.
const TIMEOUT: Duration = Duration::from_secs(4);

/// One line about what the user sees, or None when the shell cannot tell.
pub fn describe() -> Option<String> {
    let (bundle, app, title) = sessions::front_window()?;
    if let Some(line) = from_pack(&bundle) {
        return Some(line);
    }
    let title = title.trim();
    Some(if title.is_empty() || title == app { app } else { format!("{app}, window \"{title}\"") })
}

fn from_pack(bundle: &str) -> Option<String> {
    let script = paths::data_dir().join("tools").join("front.py");
    if !script.is_file() {
        return None;
    }
    let mut child = platform::python_script(&script)
        .arg(bundle)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .ok()?;
    let mut stdout = child.stdout.take()?;
    let reader = thread::spawn(move || {
        let mut text = String::new();
        let _ = stdout.read_to_string(&mut text);
        text
    });
    let started = Instant::now();
    loop {
        match child.try_wait() {
            Ok(Some(_)) => break,
            Ok(None) if started.elapsed() < TIMEOUT => thread::sleep(Duration::from_millis(20)),
            _ => {
                let _ = child.kill();
                let _ = child.wait();
                eprintln!("front: front.py did not answer in {} s", TIMEOUT.as_secs());
                return None;
            }
        }
    }
    let line = reader.join().ok()?.trim().to_string();
    (!line.is_empty()).then_some(line)
}
