//! Button-to-action mapping, read from ~/.config/kuterlapa/mapping.json:
//!   { "A": "Return", "X": "dictate", "X double": "draft", "R3": "click",
//!     "LeftStick": "scroll", "RightStick": "mouse" }
//! A key is a button name, optionally followed by " double" or " hold".
//! Keys ending in "Stick" set what an analog stick does; the platform shell
//! handles stick movement itself. The file is read again when it changes,
//! so a new mapping needs no restart.
//!
//! Modes: the "mode" action (L in the example) goes from the general mode
//! to the application mode, then to the options, and back. A mode's layer
//! lists only the buttons it changes; the others keep their general action.
//!   "modes": {
//!     "iTerm":   { "apps": ["com.googlecode.iterm2"], "Left": "cmd+shift+[" },
//!     "options": { "Left": "previous-profile", "Right": "next-profile" }
//!   }
//! In the application mode, the layer whose "apps" (bundle ids) hold the
//! application in front applies; "options" is the options mode's layer.

use crate::gestures::Has;
use crate::paths;
use std::collections::{BTreeMap, HashMap};
use std::fs;
use std::path::PathBuf;
use std::time::SystemTime;

#[derive(Debug, Clone, PartialEq)]
pub enum Action {
    /// Press a key combination, for example "Return" or "ctrl+Left". The
    /// platform shell knows the key names.
    Key(String),
    /// Send a request to the speech provider, for example "toggle".
    Speech(String),
    /// Run a shell command.
    Command(String),
    /// Erase the text of the last dictation and stop the recording.
    /// With nothing to erase, press the fallback key, if any.
    EraseDictation { fallback: Option<String> },
    /// End the dictation, if one runs, wait for its last words, then press
    /// the key, if any. "finish-dictation|Return" makes one button both
    /// "I am done speaking" and "send".
    FinishDictation { then: Option<String> },
    /// Dictate into a draft in the overlay. The first press starts the
    /// draft; each next one adds speech that the model applies to it.
    Draft,
    /// Switch to the next model profile.
    NextProfile,
    /// Switch to the previous model profile, after one press too many.
    PreviousProfile,
    /// Start or stop dictation into the application in front. While a
    /// draft is open, work on the draft instead.
    Dictate,
    /// A mouse action at the pointer: "click", "double-click", "right-click".
    Mouse(String),
    /// Record a message to the session's conversation, or send it.
    Chat,
    /// Record a one-off command, or send it.
    Command1,
    /// Read answers aloud, or stop.
    VoiceToggle,
    /// Show the last answer again.
    Recall,
    /// Start a new conversation in the current session.
    NewConversation,
    /// Stop the narrator now, without changing the voice mode.
    VoiceStop,
    /// Show what each button does, or hide it.
    Help,
    /// Show the recently used sessions, or hide them.
    Sessions,
    /// Show today's token statistics, or hide them.
    Usage,
    /// Answer the question of the Claude Code in iTerm's front tab, in the
    /// overlay, without a model.
    ClaudeAsk,
    /// Open the large chat view, or close it.
    View,
    /// Go to the next mode: general, application, options.
    Mode,
    /// Lock the controller, or unlock it: while locked, only this works.
    Lock,
    /// Choose the microphone: the system's default input, or another.
    Microphone,
    /// Choose the narrator's voice.
    NarratorVoice,
    /// Choose what recognizes speech: Whisper or Cohere Transcribe.
    SpeechBackend,
    /// Private mode on or off: speech is recognized, but no recording or
    /// its text is saved.
    SpeechPrivate,
}

impl Action {
    pub fn parse(spec: &str) -> Option<Action> {
        match spec {
            "chat" => return Some(Action::Chat),
            "command" => return Some(Action::Command1),
            "voice-toggle" => return Some(Action::VoiceToggle),
            "recall" => return Some(Action::Recall),
            "previous-profile" => return Some(Action::PreviousProfile),
            "new-conversation" => return Some(Action::NewConversation),
            "voice-stop" => return Some(Action::VoiceStop),
            "help" => return Some(Action::Help),
            "sessions" => return Some(Action::Sessions),
            "usage" => return Some(Action::Usage),
            "claude-ask" => return Some(Action::ClaudeAsk),
            "view" => return Some(Action::View),
            "mode" => return Some(Action::Mode),
            "lock" => return Some(Action::Lock),
            "microphone" => return Some(Action::Microphone),
            "narrator-voice" => return Some(Action::NarratorVoice),
            "speech-backend" => return Some(Action::SpeechBackend),
            "speech-private" => return Some(Action::SpeechPrivate),
            _ => {}
        }
        if spec == "draft" {
            return Some(Action::Draft);
        }
        if spec == "dictate" {
            return Some(Action::Dictate);
        }
        if matches!(spec, "click" | "double-click" | "right-click") {
            return Some(Action::Mouse(spec.to_string()));
        }
        if spec == "next-profile" {
            return Some(Action::NextProfile);
        }
        if spec == "finish-dictation" {
            return Some(Action::FinishDictation { then: None });
        }
        if let Some(key) = spec.strip_prefix("finish-dictation|") {
            return Some(Action::FinishDictation { then: Some(key.to_string()) });
        }
        if spec == "erase-dictation" {
            return Some(Action::EraseDictation { fallback: None });
        }
        if let Some(key) = spec.strip_prefix("erase-dictation|") {
            return Some(Action::EraseDictation { fallback: Some(key.to_string()) });
        }
        if let Some(command) = spec.strip_prefix("cmd:") {
            return Some(Action::Command(command.to_string()));
        }
        if let Some(request) = spec.strip_prefix("speech:") {
            return Some(Action::Speech(request.to_string()));
        }
        if spec.is_empty() || spec.contains(char::is_whitespace) {
            return None;
        }
        Some(Action::Key(spec.to_string()))
    }
}

/// Which layer of the mapping the buttons use.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum Mode {
    #[default]
    General,
    /// The layer of the application in front, if it has one.
    App,
    Options,
}

/// A mode's buttons, and for an application layer the applications it is for.
struct Layer {
    name: String,
    apps: Vec<String>,
    actions: HashMap<String, Action>,
}

pub struct Mapping {
    path: PathBuf,
    loaded: Option<SystemTime>,
    actions: HashMap<String, Action>,
    layers: Vec<Layer>,
    options: HashMap<String, Action>,
    mode: Mode,
    /// The bundle id of the application in front, for the application mode;
    /// the daemon sets it at each press.
    front: String,
    /// "leftstick" -> "scroll", and so on; sent to the platform shell.
    sticks: BTreeMap<String, String>,
}

impl Mapping {
    pub fn new() -> Mapping {
        Mapping {
            path: paths::config_dir().join("mapping.json"),
            loaded: None,
            actions: HashMap::new(),
            layers: Vec::new(),
            options: HashMap::new(),
            mode: Mode::General,
            front: String::new(),
            sticks: BTreeMap::new(),
        }
    }

    pub fn mode(&self) -> Mode {
        self.mode
    }

    /// Goes to the next mode and returns it.
    pub fn next_mode(&mut self) -> Mode {
        self.mode = match self.mode {
            Mode::General => Mode::App,
            Mode::App => Mode::Options,
            Mode::Options => Mode::General,
        };
        self.mode
    }

    pub fn set_front(&mut self, bundle_id: &str) {
        self.front = bundle_id.to_lowercase();
    }

    /// The name of the application layer for the application in front.
    pub fn app_layer(&self) -> Option<&str> {
        self.app().map(|l| l.name.as_str())
    }

    fn app(&self) -> Option<&Layer> {
        self.layers.iter().find(|l| l.apps.iter().any(|a| *a == self.front))
    }

    /// The buttons the current mode changes.
    fn layer(&self) -> Option<&HashMap<String, Action>> {
        match self.mode {
            Mode::General => None,
            Mode::App => self.app().map(|l| &l.actions),
            Mode::Options => Some(&self.options),
        }
    }

    /// The action for a key such as "X" or "X double", in the current mode.
    pub fn action(&mut self, key: &str) -> Option<Action> {
        self.reload_if_changed();
        let key = key.to_lowercase();
        // The mode button always switches modes, so no layer can trap the
        // user in it.
        if let Some(always @ (Action::Mode | Action::Lock)) = self.actions.get(&key) {
            return Some(always.clone());
        }
        self.layer().and_then(|l| l.get(&key)).or_else(|| self.actions.get(&key)).cloned()
    }

    /// Which gestures besides a single press the button has actions for, in
    /// the current mode.
    pub fn has(&mut self, button: &str) -> Has {
        self.reload_if_changed();
        let b = button.to_lowercase();
        let any = |key: String| self.actions.contains_key(&key) || self.layer().is_some_and(|l| l.contains_key(&key));
        Has { double: any(format!("{b} double")), hold: any(format!("{b} hold")) }
    }

    fn read_modes(&mut self, modes: &serde_json::Value) {
        let Some(modes) = modes.as_object() else {
            eprintln!("bad modes in mapping.json: an object of layers, please");
            return;
        };
        for (name, layer) in modes {
            let Some(layer) = layer.as_object() else { continue };
            let mut actions = HashMap::new();
            let mut apps = Vec::new();
            for (button, spec) in layer {
                if button == "apps" {
                    apps = spec.as_array().into_iter().flatten().filter_map(|a| a.as_str()).map(str::to_lowercase).collect();
                    continue;
                }
                match spec.as_str().and_then(Action::parse) {
                    Some(action) => {
                        actions.insert(button.to_lowercase(), action);
                    }
                    None => eprintln!("bad action {spec} for button {button} in mode {name}"),
                }
            }
            if name.eq_ignore_ascii_case("options") {
                self.options = actions;
            } else {
                self.layers.push(Layer { name: name.clone(), apps, actions });
            }
        }
    }

    pub fn sticks(&self) -> &BTreeMap<String, String> {
        &self.sticks
    }

    /// Returns true if the file changed and was read again.
    pub fn reload_if_changed(&mut self) -> bool {
        let modified = fs::metadata(&self.path).and_then(|m| m.modified()).ok();
        if modified.is_some() && modified == self.loaded {
            return false;
        }
        self.loaded = modified;
        self.actions.clear();
        self.layers.clear();
        self.options.clear();
        self.sticks.clear();
        let raw: HashMap<String, serde_json::Value> = match fs::read_to_string(&self.path)
            .map_err(|e| e.to_string())
            .and_then(|t| serde_json::from_str(&t).map_err(|e| e.to_string()))
        {
            Ok(raw) => raw,
            Err(e) => {
                eprintln!("cannot read {}: {e}", self.path.display());
                return true;
            }
        };
        let mut listed: Vec<_> = raw.iter().collect();
        listed.sort_by(|a, b| a.0.cmp(b.0));
        for (button, spec) in listed {
            if button == "modes" {
                self.read_modes(spec);
                continue;
            }
            let Some(spec) = spec.as_str() else {
                eprintln!("bad action {spec} for button {button}");
                continue;
            };
            if button.to_lowercase().ends_with("stick") {
                self.sticks.insert(button.to_lowercase(), spec.to_string());
                continue;
            }
            match Action::parse(spec) {
                Some(action) => {
                    self.actions.insert(button.to_lowercase(), action);
                }
                None => eprintln!("bad action {spec:?} for button {button}"),
            }
        }
        eprintln!(
            "mapping: {} buttons, {} application layers{} from {}",
            self.actions.len(),
            self.layers.len(),
            if self.options.is_empty() { "" } else { ", options" },
            self.path.display()
        );
        true
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn mapping(json: &str) -> Mapping {
        let path = std::env::temp_dir().join(format!("kuterlapa-mapping-{}.json", std::process::id()));
        fs::write(&path, json).unwrap();
        let mut m = Mapping::new();
        m.path = path;
        m.reload_if_changed();
        m
    }

    #[test]
    fn modes_change_only_their_buttons() {
        let mut m = mapping(
            r#"{ "L": "mode", "Left": "ctrl+Left", "X": "dictate",
                 "modes": { "iTerm": { "apps": ["com.googlecode.iterm2"], "Left": "cmd+shift+[" },
                            "options": { "Left": "previous-profile", "L": "next-profile", "ZL hold": "recall" } } }"#,
        );
        assert_eq!(m.action("Left"), Some(Action::Key("ctrl+Left".into())));
        assert_eq!(m.next_mode(), Mode::App);
        m.set_front("com.googlecode.iterm2");
        assert_eq!(m.action("Left"), Some(Action::Key("cmd+shift+[".into())));
        assert_eq!(m.action("X"), Some(Action::Dictate));
        assert_eq!(m.app_layer(), Some("iTerm"));
        m.set_front("com.google.chrome");
        assert_eq!(m.action("Left"), Some(Action::Key("ctrl+Left".into())));
        assert_eq!(m.next_mode(), Mode::Options);
        assert_eq!(m.action("Left"), Some(Action::PreviousProfile));
        // The mode button stays the mode button.
        assert_eq!(m.action("L"), Some(Action::Mode));
        assert!(m.has("ZL").hold);
        assert_eq!(m.next_mode(), Mode::General);
        assert!(!m.has("ZL").hold);
    }

    #[test]
    fn parses_actions() {
        assert_eq!(Action::parse("Return"), Some(Action::Key("Return".into())));
        assert_eq!(Action::parse("speech:toggle"), Some(Action::Speech("toggle".into())));
        assert_eq!(Action::parse("cmd:open -a Slack"), Some(Action::Command("open -a Slack".into())));
        assert_eq!(
            Action::parse("erase-dictation|Escape"),
            Some(Action::EraseDictation { fallback: Some("Escape".into()) })
        );
        assert_eq!(Action::parse("erase-dictation"), Some(Action::EraseDictation { fallback: None }));
        assert_eq!(
            Action::parse("finish-dictation|Return"),
            Some(Action::FinishDictation { then: Some("Return".into()) })
        );
        assert_eq!(Action::parse("two words"), None);
    }
}
