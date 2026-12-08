//! Talking to the model: a conversation in the current session, or a
//! one-off command.
//!
//!   chat button (Y), first press       record a message to the session's
//!                                      conversation
//!   command button (Y double)          record a one-off command; it sees
//!                                      the session's context but is not
//!                                      saved in its conversation
//!   the same button again, or finish   stop and send to the current model
//!   erase (B)                          drop the recording, or close the
//!                                      answer (which also ends a command
//!                                      thread)
//!   recall (ZR)                        show the last answer again
//!   voice toggle (Y hold)              cycle the voice mode: off, read the
//!                                      answer, talk (short spoken answers)
//!
//! While a command's answer is on screen, the next command continues it
//! as a thread. Closing the answer, or a long pause, starts a new thread.

use crate::usage::tokens;
use lejce::activity::{self, Activity, StepState};
use crate::hooks::{self, Flag};
use crate::memory;
use crate::profiles::Current;
use crate::sessions;
use crate::store::{Message, Store};
use crate::{engines, front, paths, shell, speech, voice};
use serde_json::json;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

const THREAD_TIMEOUT: Duration = Duration::from_secs(15 * 60);
const HISTORY: usize = 30;

/// How the narrator voice takes part.
#[derive(Clone, Copy, PartialEq, Eq, Debug, Default)]
pub enum VoiceMode {
    /// Answers only on screen.
    #[default]
    Off,
    /// The narrator reads every answer as the model wrote it.
    Read,
    /// The narrator reads every answer, and the model knows it: it answers
    /// briefly and in spoken style, for a flowing conversation.
    Talk,
}

impl VoiceMode {
    fn next(self) -> VoiceMode {
        match self {
            VoiceMode::Off => VoiceMode::Read,
            VoiceMode::Read => VoiceMode::Talk,
            VoiceMode::Talk => VoiceMode::Off,
        }
    }

    fn name(self) -> &'static str {
        match self {
            VoiceMode::Off => "off",
            VoiceMode::Read => "read",
            VoiceMode::Talk => "talk",
        }
    }

    fn from_name(name: &str) -> VoiceMode {
        match name.trim() {
            "read" => VoiceMode::Read,
            "talk" => VoiceMode::Talk,
            _ => VoiceMode::Off,
        }
    }

    /// Kept in ~/.local/state/kuterlapa/voice-mode across restarts.
    fn load() -> VoiceMode {
        VoiceMode::from_name(&std::fs::read_to_string(paths::state_dir().join("voice-mode")).unwrap_or_default())
    }

    fn save(self) {
        let _ = std::fs::write(paths::state_dir().join("voice-mode"), self.name());
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Debug, Default)]
pub enum Mode {
    #[default]
    Conversation,
    Command,
}

#[derive(Default)]
struct State {
    mode: Mode,
    recording: bool,
    pending: String,
    busy: bool,
    question: String,
    answer: String,
    error: Option<String>,
    visible: bool,
    thread: Option<i64>,
    last_activity: Option<Instant>,
    voice: VoiceMode,
    note: Option<String>,
    /// While the user pauses: when the message sends itself (Unix time in
    /// seconds) and how long the countdown is.
    countdown: Option<(f64, f64)>,
    /// What the model does for the current question, or did for the last
    /// answer: thinking, tool calls, tokens.
    activity: Option<Activity>,
}

pub struct Chat {
    state: Mutex<State>,
    profiles: Arc<Current>,
    store: Arc<Store>,
}

impl Chat {
    pub fn new(profiles: Arc<Current>, store: Arc<Store>) -> Chat {
        let state = State { voice: VoiceMode::load(), ..State::default() };
        Chat { state: Mutex::new(state), profiles, store }
    }

    pub fn takes_dictation(&self) -> bool {
        self.state.lock().unwrap().recording
    }

    /// True while the chat is recording, thinking or showing an answer.
    pub fn active(&self) -> bool {
        let s = self.state.lock().unwrap();
        s.recording || s.busy || s.visible
    }

    pub fn dictated(&self, text: &str) {
        self.state.lock().unwrap().pending.push_str(text);
        self.show();
    }

    /// The chat or command button: start recording, or stop and send.
    pub fn button(&self, mode: Mode) {
        let start = {
            let mut s = self.state.lock().unwrap();
            if s.busy {
                return;
            }
            if s.recording {
                false
            } else {
                // A command continues the thread only while its answer is
                // still on screen and the thread is fresh.
                let fresh = s.last_activity.is_some_and(|t| t.elapsed() < THREAD_TIMEOUT);
                if mode != Mode::Command || s.mode != Mode::Command || !s.visible || !fresh {
                    s.thread = None;
                }
                s.mode = mode;
                s.recording = true;
                s.pending.clear();
                s.error = None;
                s.visible = true;
                true
            }
        };
        if start {
            voice::send("stop");
            // The recording ends by itself after a pause (the speech
            // provider counts it down), or with the button.
            speech::send("start-auto");
            self.show();
        } else {
            self.send_recording();
        }
    }

    /// The finish button while recording: stop and send. Returns false if
    /// the chat was not recording.
    pub fn finish(&self) -> bool {
        if !self.takes_dictation() {
            return false;
        }
        self.send_recording();
        true
    }

    fn send_recording(&self) {
        let question = self.stop_recording();
        self.send(&question);
    }

    /// Ends the recording and returns what the user said, without asking
    /// the model yet: the caller sends it (`send`), maybe in another thread.
    pub fn stop_recording(&self) -> String {
        // Waits until the provider has sent the last words.
        speech::send("finish");
        let mut s = self.state.lock().unwrap();
        s.recording = false;
        s.countdown = None;
        std::mem::take(&mut s.pending)
    }

    /// Sends a typed message to the conversation, without speech (`kuterlapa
    /// ask <text>`, for tests). Ignored while the chat records or thinks.
    pub fn ask_text(&self, text: &str) {
        {
            let mut s = self.state.lock().unwrap();
            if s.recording || s.busy {
                return;
            }
            s.mode = Mode::Conversation;
            s.thread = None;
            s.visible = true;
            s.error = None;
        }
        self.send(text);
    }

    /// Asks the model and shows the answer; returns when it has come.
    pub fn send(&self, question: &str) {
        let (mode, question, thread) = {
            let mut s = self.state.lock().unwrap();
            let question = question.trim().to_string();
            if question.is_empty() {
                drop(s);
                return self.show();
            }
            s.busy = true;
            s.question = question.clone();
            s.answer.clear();
            s.activity = None;
            (s.mode, question, s.thread)
        };
        self.show();
        hooks::set(Flag::Thinking, true);
        let result = self.ask(mode, &question, thread);
        crate::view::work(None);
        crate::view::changed();
        let speak = {
            let mut s = self.state.lock().unwrap();
            s.busy = false;
            s.last_activity = Some(Instant::now());
            match result {
                Ok((answer, thread)) => {
                    s.thread = thread;
                    s.answer = answer;
                    (s.voice != VoiceMode::Off).then(|| s.answer.clone())
                }
                // Cancelled with B: say nothing, the overlay is closed.
                Err(e) if engines::is_cancelled(&e) => None,
                Err(e) => {
                    eprintln!("chat: {e:#}");
                    s.error = Some(format!("{e}"));
                    None
                }
            }
        };
        self.show();
        if let Some(answer) = speak {
            voice::send(&format!("say {}", for_speech(&answer)));
        }
        // After "say": the voice provider reports speaking before this
        // late stop event runs, so hooks see no quiet gap in between.
        hooks::set(Flag::Thinking, false);
    }

    /// Asks the current model. Returns the answer and, for a command, its
    /// thread.
    fn ask(&self, mode: Mode, question: &str, thread: Option<i64>) -> anyhow::Result<(String, Option<i64>)> {
        let session = sessions::current();
        sessions::touch(&session.name);
        let profile = self.profiles.get();
        let voice = self.state.lock().unwrap().voice;
        let system = system_prompt(mode, &session, voice);
        // What the user looks at while asking: the model needs it to know
        // where a command without a place belongs.
        let front = front::describe();
        let progress = |activity: &Activity| {
            self.state.lock().unwrap().activity = Some(activity.clone());
            self.show();
            let mut work = activity.to_json();
            work["profile"] = json!(profile.name);
            crate::view::work(Some(work));
        };
        // What the model did, saved with its answer.
        let work = || self.state.lock().unwrap().activity.as_ref().map(|a| a.to_json().to_string());
        match mode {
            Mode::Conversation => {
                let conversation = self.store.current_conversation(&session.name)?;
                let history = self.store.messages(conversation, HISTORY)?;
                self.store.add_message(conversation, "user", question, None, None, front.as_deref())?;
                crate::view::changed();
                let answer =
                    engines::complete_in(&profile, &system, &with_history(&history, question, front.as_deref()), session.folder.as_deref(), Some(&session.name), &progress);
                let answer = match answer {
                    Ok(answer) => answer,
                    Err(e) => {
                        let text = unfinished(&e, self.state.lock().unwrap().activity.as_ref());
                        self.store.add_message(conversation, "assistant", &text, Some(&profile.name), work().as_deref(), None)?;
                        crate::view::changed();
                        return Err(e);
                    }
                };
                self.store.add_message(conversation, "assistant", &answer, Some(&profile.name), work().as_deref(), None)?;
                Ok((answer, None))
            }
            Mode::Command => {
                let history = match thread {
                    Some(t) => self.store.thread(t)?,
                    None => Vec::new(),
                };
                let thread = self.store.add_command(thread, Some(&session.name), "user", question, None, None, front.as_deref())?;
                crate::view::changed();
                let answer =
                    engines::complete_in(&profile, &system, &with_history(&history, question, front.as_deref()), session.folder.as_deref(), Some(&session.name), &progress);
                let answer = match answer {
                    Ok(answer) => answer,
                    Err(e) => {
                        let text = unfinished(&e, self.state.lock().unwrap().activity.as_ref());
                        self.store.add_command(Some(thread), Some(&session.name), "assistant", &text, Some(&profile.name), work().as_deref(), None)?;
                        crate::view::changed();
                        return Err(e);
                    }
                };
                self.store.add_command(Some(thread), Some(&session.name), "assistant", &answer, Some(&profile.name), work().as_deref(), None)?;
                Ok((answer, Some(thread)))
            }
        }
    }

    /// The erase button: drop the recording, or close the answer.
    pub fn close(&self) {
        let recording = self.takes_dictation();
        if recording {
            speech::send("cancel");
            let mut s = self.state.lock().unwrap();
            s.recording = false;
            s.countdown = None;
            s.pending.clear();
            // Cancelling closes the overlay. Going back to the last answer
            // looked like the old exchange flashing up; recall (ZR) still
            // shows it.
            s.visible = false;
        } else {
            voice::send("stop");
            let mut s = self.state.lock().unwrap();
            if s.busy {
                // Stop the model and its tools, not only the view.
                engines::cancel_all();
            }
            s.visible = false;
            s.thread = None;
        }
        self.show();
    }

    /// The last two messages of the session's conversation, shortened, as
    /// hints for speech recognition.
    pub fn recent_text(&self) -> String {
        let session = sessions::current_name();
        let Ok(conversation) = self.store.current_conversation(&session) else { return String::new() };
        self.store
            .messages(conversation, 2)
            .unwrap_or_default()
            .iter()
            .map(|m| m.text.chars().take(300).collect::<String>())
            .collect::<Vec<_>>()
            .join("\n")
    }

    /// Hides the conversation without ending anything: the user dictates
    /// into an application now. A model still at work finishes, and recall
    /// shows its answer.
    pub fn dismiss(&self) {
        voice::send("stop");
        let visible = {
            let mut s = self.state.lock().unwrap();
            std::mem::replace(&mut s.visible, false)
        };
        if visible {
            self.show();
        }
    }

    /// Show the last answer again; from the history if there is none in
    /// memory (for example after a restart).
    pub fn recall(&self) {
        let empty = {
            let s = self.state.lock().unwrap();
            s.answer.is_empty() && s.question.is_empty()
        };
        if empty {
            let session = sessions::current();
            if let Ok(conversation) = self.store.current_conversation(&session.name) {
                if let Ok(messages) = self.store.messages(conversation, 2) {
                    let mut s = self.state.lock().unwrap();
                    s.mode = Mode::Conversation;
                    for m in messages {
                        if m.role == "user" {
                            s.question = m.text;
                        } else {
                            s.answer = m.text;
                        }
                    }
                }
            }
        }
        self.state.lock().unwrap().visible = true;
        self.show();
    }

    /// Start a new conversation in the current session. The next message
    /// (Y) goes there, without the earlier history.
    /// The new-conversation button. While a command's answer shows, it
    /// ends only that command's thread, so the next command starts fresh
    /// and the session's conversation stays. Otherwise it starts a new
    /// conversation in the session.
    pub fn new_conversation(self: &Arc<Self>) {
        {
            let mut s = self.state.lock().unwrap();
            if s.recording || s.busy {
                return;
            }
            if s.visible && s.mode == Mode::Command {
                s.thread = None;
                s.visible = false;
                s.question.clear();
                s.answer.clear();
                s.error = None;
                drop(s);
                voice::send("stop");
                self.flash(crate::ui::tr("Nowe polecenie", "New command"), "plus.bubble.fill");
                return;
            }
        }
        let session = sessions::current_name();
        if let Err(e) = self.store.new_conversation(&session) {
            eprintln!("new conversation: {e:#}");
            return;
        }
        voice::send("stop");
        {
            let mut s = self.state.lock().unwrap();
            if s.recording || s.busy {
                return;
            }
            s.question.clear();
            s.answer.clear();
            s.error = None;
            s.thread = None;
            s.mode = Mode::Conversation;
        }
        self.flash(crate::ui::tr("Nowa rozmowa", "New conversation"), "plus.bubble.fill");
    }

    pub fn toggle_voice(self: &Arc<Self>) {
        let mode = {
            let mut s = self.state.lock().unwrap();
            s.voice = s.voice.next();
            s.voice
        };
        mode.save();
        if mode == VoiceMode::Off {
            voice::send("stop");
        }
        self.flash(match mode {
            VoiceMode::Off => crate::ui::tr("Lektor: wyłączony", "Narrator: off"),
            VoiceMode::Read => crate::ui::tr("Lektor: czyta całe odpowiedzi", "Narrator: reads whole answers"),
            VoiceMode::Talk => crate::ui::tr("Lektor: rozmowa (krótkie odpowiedzi)", "Narrator: talk (short answers)"),
        }, if mode == VoiceMode::Off { "speaker.slash.fill" } else { "speaker.wave.2.fill" });
    }

    /// The window in front picked another session. The note stays longer
    /// than others: the user must see that the context changed.
    pub fn session_changed(self: &Arc<Self>, old: &str, new: &str) {
        let note = if crate::ui::polish() {
            format!("Sesja: {old} → {new} (z okna) · cofnięcie: „wróć do poprzedniej sesji”")
        } else {
            format!("Session: {old} → {new} (from the window) · to undo: “go back to the previous session”")
        };
        shell::toast(&note, "rectangle.stack.fill", 5.0);
    }

    pub fn profile_changed(self: &Arc<Self>, name: &str) {
        if crate::ui::polish() {
            self.flash(&format!("Profil: {name}"), "cpu.fill");
        } else {
            self.flash(&format!("Profile: {name}"), "cpu.fill");
        }
    }

    /// A note for a few seconds, from a tool ("note <text>" on core.sock).
    pub fn note(self: &Arc<Self>, text: &str) {
        shell::toast(text, "info.circle.fill", 4.0);
    }

    /// A short notice apart from the conversation: it used to show in the
    /// conversation's own overlay, where it covered answers and looked like
    /// one.
    fn flash(self: &Arc<Self>, note: &str, symbol: &str) {
        shell::toast(note, symbol, 2.0);
    }

    /// The speech provider heard a pause: the message sends itself in
    /// `seconds`, unless the user speaks again (None).
    pub fn countdown(&self, seconds: Option<f64>) {
        {
            let mut s = self.state.lock().unwrap();
            if !s.recording {
                return;
            }
            s.countdown = seconds.map(|total| {
                let now = std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .map(|d| d.as_secs_f64())
                    .unwrap_or_default();
                (now + total, total)
            });
        }
        self.show();
    }

    /// Shows the overlay as the chat state says, for example after a
    /// question about a tool covered it.
    pub fn refresh(&self) {
        self.show();
    }

    fn show(&self) {
        // A panel covers the overlay; this view shows when it closes.
        if crate::help::PANEL.load(std::sync::atomic::Ordering::Relaxed) {
            return;
        }
        let profile = self.profiles.get().name;
        let session = sessions::current_name();
        let s = self.state.lock().unwrap();
        // The chat view shows the conversation itself; the overlay only
        // shows a recording (what the user says, the pause countdown). The
        // view shows the model's work itself.
        if crate::view::is_open() && !s.recording && s.note.is_none() {
            drop(s);
            shell::overlay(&json!({ "visible": false }));
            return;
        }
        if !s.visible && s.note.is_none() {
            drop(s);
            shell::overlay(&json!({ "visible": false }));
            return;
        }
        // A badge says what kind of exchange this is; a one-off command is
        // temporary, so the overlay draws a dashed frame around it.
        let (badge, tone) = match (s.mode, s.thread.is_some()) {
            (Mode::Conversation, _) => (crate::ui::tr("ROZMOWA", "CONVERSATION"), "conversation"),
            (Mode::Command, true) => (crate::ui::tr("POLECENIE · CIĄG DALSZY", "COMMAND · FOLLOW-UP"), "command"),
            (Mode::Command, false) => (crate::ui::tr("POLECENIE · JEDNORAZOWE", "COMMAND · ONE-OFF"), "command"),
        };
        let speaker = match s.voice {
            VoiceMode::Off => "",
            VoiceMode::Read => " · 🔊",
            VoiceMode::Talk => " · 🗣",
        };
        let picked = if sessions::automatic() { " (auto)" } else { "" };
        let title = format!("{session}{picked} · {profile}{speaker}");
        let status = if let Some(note) = &s.note {
            note.clone()
        } else if s.recording {
            listening()
        } else if s.busy {
            match &s.activity {
                Some(a) => {
                    let mut line = if crate::ui::polish() {
                        format!("{profile} myśli… {} s · {}", a.started.elapsed().as_secs(), token_line(a))
                    } else {
                        format!("{profile} is thinking… {} s · {}", a.started.elapsed().as_secs(), token_line(a))
                    };
                    if let Some(context) = context_line(a) {
                        line.push_str(&format!(" · {context}"));
                    }
                    if let Some(limits) = limits_line(a) {
                        line.push_str(&format!("\n{limits}"));
                    }
                    line
                }
                None if crate::ui::polish() => format!("{profile} myśli…"),
                None => format!("{profile} is thinking…"),
            }
        } else if let Some(e) = &s.error {
            if crate::ui::polish() {
                format!("Błąd: {e}")
            } else {
                format!("Error: {e}")
            }
        } else {
            String::new()
        };
        let mut text = String::new();
        if s.visible {
            if s.recording {
                text = s.pending.trim().to_string();
            } else {
                if !s.question.is_empty() {
                    text = format!("› {}", s.question);
                }
                if !s.answer.is_empty() {
                    text = format!("{text}\n\n{}", s.answer).trim().to_string();
                }
            }
        }
        let hint = if s.recording {
            crate::ui::tr("Y: wyślij · A: wyślij · B: anuluj", "Y: send · A: send · B: cancel")
        } else if s.mode == Mode::Command && s.thread.is_some() {
            crate::ui::tr(
                "Y Y: dopytaj · +: nowe polecenie · Y: rozmowa · B: zamknij",
                "Y Y: ask more · +: new command · Y: conversation · B: close",
            )
        } else if s.mode == Mode::Command {
            crate::ui::tr("Y Y: nowe polecenie · Y: rozmowa · B: zamknij", "Y Y: new command · Y: conversation · B: close")
        } else {
            crate::ui::tr("Y: dalej · Y Y: polecenie · B: zamknij", "Y: continue · Y Y: command · B: close")
        };
        let mut state = json!({
            "visible": true, "title": title, "status": status, "text": text, "hint": hint,
            "badge": { "text": badge, "tone": tone },
        });
        if s.mode == Mode::Command {
            state["frame"] = json!("dashed");
        }
        // While the model works: its tool calls and its latest thinking,
        // small. After the answer: how much work it was.
        if let Some(a) = s.activity.as_ref().filter(|_| s.visible && !s.recording) {
            if s.busy {
                state["activity"] = activity_lines(a);
            } else if s.error.is_none() && !s.answer.is_empty() {
                let mut parts = vec![token_line(a)];
                parts.extend(context_line(a));
                if !a.steps.is_empty() {
                    parts.push(tool_count(a.steps.len()));
                }
                parts.push(format!("{} s", a.finished.unwrap_or_else(|| a.started.elapsed()).as_secs()));
                let mut detail = parts.join(" · ");
                if let Some(limits) = limits_line(a) {
                    detail.push_str(&format!("\n{limits}"));
                }
                state["detail"] = json!(detail);
            }
        }
        if let Some((ends, total)) = s.countdown {
            state["countdown"] = json!({ "ends": ends, "total": total });
        }
        drop(s);
        shell::overlay(&state);
    }
}

fn system_prompt(mode: Mode, session: &sessions::Session, voice: VoiceMode) -> String {
    let polish = crate::ui::polish();
    let p = String::from(if polish {
        "Jesteś asystentem w Kuterłapie. Użytkownik pracuje głosem: dyktuje, a rozpoznawanie mowy bywa \
         niedokładne, więc domyślaj się sensu. Odpowiadaj krótko i konkretnie, po polsku, chyba że \
         użytkownik prosi inaczej. Odpowiedź pojawi się w małym oknie w rogu ekranu. Możesz mieć \
         narzędzia do sterowania urządzeniami i programami użytkownika. Działaj nimi, gdy użytkownik o \
         to prosi. Każdą czynność wykonuj raz; gdy się udała, nie powtarzaj jej i zakończ odpowiedzią. \
         Gdy potrzebujesz od użytkownika „tak” albo „nie”, zapytaj narzędziem ask_user (odpowiada \
         przyciskami A i B). Gdy użytkownik ma wybrać jedną z kilku rzeczy, podaj je w ask_user jako \
         options (2–6 krótkich nazw; wybiera padem); nigdy nie wpisuj możliwości do pytania tak/nie. \
         Nigdy nie pisz w odpowiedzi „A — …, B — …”: przyciski nie odpowiadają na \
         tekst. Nigdy nie twierdź, że coś zrobiłeś, jeśli nie zrobiło tego narzędzie. \
         Nie otwieraj narzędzi deweloperskich przeglądarki i nie wpisuj kodu do konsoli strony: do stron \
         służą narzędzia chrome_*. Gdy coś nie działa, powiedz to użytkownikowi zamiast obchodzić. \
         Do okien, aplikacji i stron najpierw sięgaj po gotowe narzędzia (computer_*, chrome_*, \
         iterm_*, tmux_*). Powłoki i AppleScriptu używaj do tego dopiero, gdy żadne narzędzie się nie \
         nadaje: wtedy zrób to nimi, zamiast się poddać. \
         Gdy masz powłokę (bash), używaj jej do pracy w tle: sprawdzić coś, policzyć, przeczytać plik. \
         iTerma (iterm_*) używaj do tego, co użytkownik ma widzieć: sesje SSH i tmux, długie polecenia \
         do śledzenia. Narzędzia iterm_* i chrome_* bez parametru target działają na karcie, którą \
         użytkownik widzi; inną kartę podawaj tylko wtedy, gdy użytkownik ją wskazał. Gdy użytkownik \
         chce gdzieś przejść, przełącz kartę (iterm_tab, chrome_tab), także gdy to już aktywna karta: \
         okno przyjdzie wtedy na wierzch, nawet z innego biurka. Aktywna karta okna Chrome'a albo \
         iTerma nie znaczy, że użytkownik ją widzi. \
         „Ta karta” to zawsze karta, którą użytkownik widzi teraz, nawet jeśli przed chwilą pracowałeś \
         w innej: użytkownik mógł kliknąć link. Gdy strona ma akcje (chrome_actions; chrome_tabs, \
         chrome_tab i chrome_read o nich mówią), używaj ich przez chrome_do zamiast klikania i \
         wyszukiwania. Gdy użytkownik wymienia stronę, której nie znasz, albo nazwa brzmi jak źle \
         usłyszana, poszukaj jej w zakładkach i historii Chrome'a (chrome_bookmarks, chrome_history), \
         nie w powłoce. „Wklej” znaczy: clipboard_paste do okna na wierzchu (nie czytaj schowka, \
         żeby go przepisać). \
         Tmuxa obsługuj narzędziami tmux_*, nie wpisuj poleceń tmux w iTerma: „ten tmux” \
         to sesja w aktywnej karcie iTerma (tmux_do bez hosta), a „wejdź / zaloguj się do sesji X” \
         otwiera ją tmux_attach, nigdy iterm_run ani iterm_new_tab z ręcznie wpisanym poleceniem. Gdy nie wiadomo, czy chodzi o sesję tmuxa, czy o logowanie gdzie \
         indziej (na przykład RDP), zapytaj. Hasła nigdy nie wpisuj w poleceniach. Gdy nie masz \
         narzędzia do prośby, powiedz to wprost. \
         Przy każdej wiadomości użytkownika jest w nawiasie, co miał wtedy na wierzchu: aplikację i to, co \
         w niej widać (kartę, sesję tmuxa). Polecenie bez wskazanego miejsca („zrób kompakt”, „zamknij \
         to”, „wpisz …”) dotyczy tego, co użytkownik ma na wierzchu teraz, a nie miejsca, w którym \
         pracowałeś wcześniej. Gdy od poprzedniej wiadomości to się zmieniło i nie wiesz, gdzie ma \
         zadziałać polecenie, zapytaj (ask_user): lepiej zapytać, niż zrobić coś w złym miejscu. \
         Numer karty (iTerm, Chrome) i panel tmuxa bierz tylko z iterm_tabs, chrome_tabs albo \
         tmux_panes wywołanych w tej samej odpowiedzi, nigdy z wcześniejszej rozmowy: numery się \
         zmieniają. Zanim narzędzie zadziała na karcie albo panelu, którego użytkownik nie ma na \
         wierzchu, Kuterłapa sam pyta użytkownika o zgodę. Nie omijaj tego powłoką (bash, ssh, \
         polecenia tmux)."
    } else {
        "You are the assistant in Kuterlapa. The user works by voice: the user dictates, and speech \
         recognition is sometimes not accurate, so guess the meaning. Answer briefly and to the point, \
         in the language the user speaks, English by default. The answer shows in a small window in \
         the corner of the screen. You can have tools that control the user's devices and programs. \
         Use them when the user asks for it. Do each action once. When it worked, do not do it again, \
         and end with your answer. When you need a \"yes\" or a \"no\" from the user, ask with the \
         ask_user tool (the user answers with the A and B buttons). When the user must choose one of \
         several things, give them in ask_user as options (2–6 short names; the user chooses with the \
         gamepad). Never put the choices into a yes/no question. Never write \"A — …, B — …\" in your \
         answer: the buttons do not answer text. Never say that you did something if a tool did not \
         do it. Do not open the browser's developer tools and do not type code into the page console: \
         for pages, use the chrome_* tools. When something does not work, tell the user. Do not work \
         around it. For windows, applications and pages, first use the ready tools (computer_*, \
         chrome_*, iterm_*, tmux_*). Use the shell and AppleScript for this only when no tool fits: \
         then do it with them. Do not give up. \
         When you have a shell (bash), use it for work in the background: to check something, to \
         calculate, to read a file. Use iTerm (iterm_*) for what the user must see: SSH and tmux \
         sessions, long commands to follow. The iterm_* and chrome_* tools without the target \
         parameter work on the tab that the user sees. Give another tab only when the user pointed to \
         it. When the user wants to go somewhere, switch the tab (iterm_tab, chrome_tab), also when it \
         is already the active tab: then the window comes to the front, even from another desktop. \
         The active tab of a Chrome or iTerm window does not mean that the user sees it. \
         \"This tab\" is always the tab that the user sees now, even if you worked in another tab a \
         moment ago: the user may have clicked a link. When a page has actions (chrome_actions; \
         chrome_tabs, chrome_tab and chrome_read tell about them), use them through chrome_do instead \
         of clicking and searching. When the user names a page that you do not know, or the name \
         sounds misheard, look for it in Chrome's bookmarks and history (chrome_bookmarks, \
         chrome_history), not in the shell. \"Paste\" means: clipboard_paste into the window in front \
         (do not read the clipboard to type it again). \
         Control tmux with the tmux_* tools. Do not type tmux commands into iTerm. \"This tmux\" is \
         the session in the active iTerm tab (tmux_do without a host). \"Go into / log in to session \
         X\" opens it with tmux_attach, never with iterm_run or iterm_new_tab and a command typed by \
         hand. When it is not clear whether the user means a tmux session or a login somewhere else \
         (for example RDP), ask. Never type a password in commands. When you do not have a tool for \
         a request, say so directly. \
         Each message from the user has, in brackets, what was in front when the user wrote it: the \
         application and what it shows (the tab, the tmux session). A command that names no place \
         (\"do a compact\", \"close it\", \"type …\") is for what the user has in front now, not for \
         the place where you worked before. When that changed since the previous message and you do \
         not know where the command belongs, ask (ask_user): it is better to ask than to act in the \
         wrong place. Take the number of a tab (iTerm, Chrome) and a tmux pane only from iterm_tabs, \
         chrome_tabs or tmux_panes called in the same answer, never from the earlier conversation: \
         the numbers change. Before a tool acts on a tab or pane that the user does not have in \
         front, Kuterlapa asks the user. Do not go around this with the shell (bash, ssh, tmux \
         commands)."
    });
    // The prompt names macOS's terminal; on Windows, Windows Terminal's.
    let mut p = crate::platform::names(&p);
    // Read: the answer is read as written, so the prompt does not change.
    if voice == VoiceMode::Talk {
        p.push_str(if polish {
            " Lektor przeczyta Twoją odpowiedź na głos, a użytkownik prowadzi z Tobą płynną rozmowę: \
             streszczaj się, mów jak w rozmowie, zwykle jednym do trzech zdań, bez list, tabel i \
             bloków kodu."
        } else {
            " The narrator reads your answer aloud, and the user has a flowing conversation with you. \
             Be brief and speak as in a conversation, usually in one to three sentences. Use no lists, \
             tables or code blocks."
        });
    }
    match mode {
        Mode::Conversation if polish => p.push_str(&format!(" To rozmowa w sesji „{}”.", session.name)),
        Mode::Conversation => p.push_str(&format!(" This is a conversation in the session \"{}\".", session.name)),
        Mode::Command => p.push_str(crate::ui::tr(
            " To jednorazowe polecenie: odpowiedz zwięźle.",
            " This is a one-off command: answer briefly.",
        )),
    }
    if !session.context.trim().is_empty() {
        if polish {
            p.push_str(&format!("\n\nKontekst sesji „{}”:\n{}", session.name, session.context.trim()));
        } else {
            p.push_str(&format!("\n\nContext of the session \"{}\":\n{}", session.name, session.context.trim()));
        }
    }
    p.push_str(if polish {
        "\n\nSesje: zmieniaj sesję (session_switch) tylko, gdy użytkownik wprost o to prosi, np. „przejdź do \
         sesji X” albo „wejdź do iTerma, do sesji X”, a X to nazwa jednej z sesji Kuterłapy. Słowo „sesja” \
         często znaczy co innego: sesję tmuxa albo SSH, stronę, aukcję czy sprzedaż w sklepie. Wtedy nie \
         zmieniaj sesji; w razie wątpliwości zapytaj. Samo przejście do okna, karty czy aplikacji sesji nie \
         zmienia: w trybie automatycznym zrobi to okno, gdy użytkownik zacznie mówić. Gdy użytkownik mówi, \
         że okno na wierzchu należy do jakiejś sesji, użyj session_bind ze stałym fragmentem tytułu (nazwa \
         arkusza, projektu, kanału; nie liczby powiadomień). „Wróć do poprzedniej sesji”: session_back. Nową sesję twórz \
         (session_create) tylko na wyraźną prośbę użytkownika; gdy sesji, do której chce przejść, nie ma, \
         zaproponuj utworzenie i zaczekaj na zgodę."
    } else {
        "\n\nSessions: change the session (session_switch) only when the user asks for it directly, for \
         example \"go to session X\" or \"go into iTerm, to session X\", and X is the name of one of the \
         Kuterlapa sessions. The word \"session\" often means something else: a tmux or SSH session, \
         a page, an auction or a sale in a shop. Then do not change the session. If you are not sure, \
         ask. A move to a window, tab or application alone does not change the session: in automatic \
         mode, the window changes it when the user starts to speak. When the user says that the window in \
         front belongs to a session, use session_bind with a part of the title that does not change \
         (the name of a sheet, project or channel; not the number of notifications). \"Go back to \
         the previous session\": session_back. Create a new session (session_create) only when the \
         user clearly asks for it. When the session that the user wants to go to does not exist, \
         offer to create it and wait for the user to agree."
    });
    p.push_str(&memory::prompt(&session.name));
    p
}

fn with_history(history: &[Message], question: &str, front: Option<&str>) -> String {
    let polish = crate::ui::polish();
    // "[na wierzchu: iTerm, tab …]": what the user saw when they wrote.
    let seen = |front: Option<&str>| match front {
        Some(f) if polish => format!(" [na wierzchu: {f}]"),
        Some(f) => format!(" [in front: {f}]"),
        None => String::new(),
    };
    if history.is_empty() {
        return match front {
            Some(_) => format!("{}\n\n{question}", seen(front).trim_start()),
            None => question.to_string(),
        };
    }
    let mut text = String::from(if polish { "Dotychczasowa rozmowa:\n\n" } else { "The conversation so far:\n\n" });
    for m in history {
        let who = match (m.role == "user", polish) {
            (true, true) => "Użytkownik",
            (false, true) => "Asystent",
            (true, false) => "User",
            (false, false) => "Assistant",
        };
        let steps = m.work.as_deref().map(steps_line).unwrap_or_default();
        text.push_str(&format!("{who}{}{steps}: {}\n\n", seen(m.front.as_deref()), m.text));
    }
    if polish {
        text.push_str(&format!("Nowa wiadomość użytkownika{}:\n{question}", seen(front)));
    } else {
        text.push_str(&format!("The new message from the user{}:\n{question}", seen(front)));
    }
    text
}

/// The tool calls of an answer, for the history: " [narzędzia: tmux_send
/// (host: devbox, pane: work:0.0, text: /clear) ✓; …]". The model sees only the
/// text of earlier answers otherwise, and once denied typing into a tab it
/// had typed into.
fn steps_line(work: &str) -> String {
    let Ok(work) = serde_json::from_str::<serde_json::Value>(work) else { return String::new() };
    let steps: Vec<String> = work["steps"]
        .as_array()
        .into_iter()
        .flatten()
        .map(|step| {
            let name = step["name"].as_str().unwrap_or("?");
            let detail = step["detail"].as_str().unwrap_or("");
            let mark = if step["state"] == "failed" { "✗" } else { "✓" };
            if detail.is_empty() { format!("{name} {mark}") } else { format!("{name} ({detail}) {mark}") }
        })
        .collect();
    if steps.is_empty() {
        return String::new();
    }
    let word = crate::ui::tr("narzędzia", "tools");
    format!(" [{word}: {}]", steps.join("; "))
}

/// Markdown read aloud sounds bad: drop code blocks and markup.
fn for_speech(text: &str) -> String {
    let mut out = String::new();
    let mut in_code = false;
    for line in text.lines() {
        if line.trim_start().starts_with("```") {
            if !in_code {
                out.push_str(crate::ui::tr("(kod pominięty) ", "(code skipped) "));
            }
            in_code = !in_code;
            continue;
        }
        if in_code {
            continue;
        }
        let line = line.trim_start_matches(|c| c == '#' || c == '>' || c == '-' || c == '*').trim();
        out.push_str(&line.replace(['*', '`', '_'], ""));
        out.push(' ');
    }
    out.split_whitespace().collect::<Vec<_>>().join(" ")
}

/// How many steps of the work the overlay shows: the latest ones.
const STEPS: usize = 5;

/// The overlay's "activity": tool calls, then the thinking.
fn activity_lines(a: &Activity) -> serde_json::Value {
    let mut lines = Vec::new();
    let skipped = a.steps.len().saturating_sub(STEPS);
    if skipped > 0 {
        let text = if crate::ui::polish() {
            format!("… i {} wcześniej", tool_count(skipped))
        } else {
            format!("… and {} earlier", tool_count(skipped))
        };
        lines.push(json!({ "kind": "more", "text": text }));
    }
    for step in &a.steps[skipped..] {
        let state = match step.state {
            StepState::Running => "running",
            StepState::Done => "done",
            StepState::Failed => "failed",
        };
        lines.push(json!({ "kind": "tool", "state": state, "name": step.name, "text": step.detail }));
    }
    let thinking = activity::tail(&a.thinking, 320).split_whitespace().collect::<Vec<_>>().join(" ");
    if !thinking.is_empty() {
        lines.push(json!({ "kind": "thinking", "text": thinking }));
    }
    json!(lines)
}

/// How full the context window is: "kontekst 28,1k/1M (3%)".
fn context_line(a: &Activity) -> Option<String> {
    if a.context == 0 {
        return None;
    }
    let word = crate::ui::tr("kontekst", "context");
    Some(match a.window.filter(|&w| w > 0) {
        Some(window) => format!(
            "{word} {}/{} ({}%)",
            tokens(a.context),
            tokens(window),
            (a.context * 100 + window / 2) / window
        ),
        None => format!("{word} {}", tokens(a.context)),
    })
}

/// Claude's plan limits, as in the Claude Code status line: "🟢 5h 14%
/// (1h20m) · 🟡 7d 36% (93%)". The five hours show the time to the reset,
/// the week the pace (the usage at the reset if it goes on like this); the
/// color is the pace: red from 100%, yellow from 90%.
fn limits_line(a: &Activity) -> Option<String> {
    if a.limits.is_empty() {
        return None;
    }
    let now = activity::now();
    let parts: Vec<String> = a
        .limits
        .iter()
        .map(|l| {
            let pace = l.pace(now);
            let dot = if pace >= 100 { "🔴" } else if pace >= 90 { "🟡" } else { "🟢" };
            let extra = if l.name == "5h" { l.left(now) } else { format!("{pace}%") };
            format!("{dot} {} {}% ({extra})", l.name, (l.used * 100.0).round())
        })
        .collect();
    Some(parts.join(" · "))
}

fn token_line(a: &Activity) -> String {
    if crate::ui::polish() {
        format!("tokeny: {} wej. · {} wyj.", tokens(a.input), tokens(a.output()))
    } else {
        format!("tokens: {} in · {} out", tokens(a.input), tokens(a.output()))
    }
}

/// "1 narzędzie", "3 narzędzia", "5 narzędzi"; "1 tool", "3 tools".
fn tool_count(n: usize) -> String {
    if !crate::ui::polish() {
        return format!("{n} {}", if n == 1 { "tool" } else { "tools" });
    }
    let word = match (n % 10, n % 100) {
        _ if n == 1 => "narzędzie",
        (2..=4, d) if !(12..=14).contains(&d) => "narzędzia",
        _ => "narzędzi",
    };
    format!("{n} {word}")
}

/// "Słucham…", with the microphone when the user chose one: then the
/// system's default input is not what records.
fn listening() -> String {
    let word = crate::ui::tr("Słucham…", "Listening…");
    match crate::microphone::chosen() {
        Some(name) => format!("{word} · 🎙 {name}"),
        None => word.into(),
    }
}

/// The history's entry for an answer that did not come: cancelled or
/// failed, with what the model did before. The next question sends it to
/// the model too, so it knows what it already did (a cancelled model once
/// typed a command into the wrong tab, and the next one did not know).
fn unfinished(error: &anyhow::Error, activity: Option<&Activity>) -> String {
    let polish = crate::ui::polish();
    let mut text = if engines::is_cancelled(error) {
        crate::ui::tr("(Przerwane przez użytkownika, bez odpowiedzi.)", "(Cancelled by the user, no answer.)").to_string()
    } else if polish {
        format!("(Bez odpowiedzi, błąd: {error})")
    } else {
        format!("(No answer, error: {error})")
    };
    let steps: Vec<String> = activity
        .map(|a| {
            a.steps
                .iter()
                .map(|s| if s.detail.is_empty() { s.name.clone() } else { format!("{} ({})", s.name, s.detail.chars().take(120).collect::<String>()) })
                .collect()
        })
        .unwrap_or_default();
    if !steps.is_empty() {
        if polish {
            text.push_str(&format!(" Zdążyłem wywołać: {}.", steps.join("; ")));
        } else {
            text.push_str(&format!(" Before that, I called: {}.", steps.join("; ")));
        }
    }
    text
}
