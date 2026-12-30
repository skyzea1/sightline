use super::*;
use sightline_agent::{Agent, Ui};
use sightline_net::{Endpoint, Session};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{Receiver, Sender};

pub enum Update {
    State(String),
    Line(String, String),
    Stats(Stats),
    Ask(String, Sender<bool>),
    Finished(Chat),
    Voice(String),
    Error(String),
    Progress(f32),
    NewVersion(sightline_updater::Update),
    Models(Vec<sightline_net::Model>),
    Exit,
}
pub enum Work {
    Task(String),
    Reset(Chat),
    Listen,
    Speak(String),
    Unload,
    Delete,
    Check,
    Install(sightline_updater::Update),
    Discover,
}
pub struct Bridge {
    pub send: Sender<Work>,
    pub updates: Receiver<Update>,
    pub stop: Arc<AtomicBool>,
}
struct Output {
    tx: Sender<Update>,
    stop: Arc<AtomicBool>,
}
impl Output {
    fn post(&self, u: Update) {
        let _ = self.tx.send(u);
    }
}
impl Ui for Output {
    fn stopped(&self) -> bool {
        self.stop.load(Ordering::Acquire)
    }
    fn status(&self, s: &str) {
        self.post(Update::State(s.into()));
    }
    fn stats(&self, s: &Stats) {
        self.post(Update::Stats(s.clone()));
    }
    fn say(&self, role: &str, text: &str) {
        self.post(Update::Line(role.into(), text.into()));
    }
    fn confirm(&self, prompt: &str) -> bool {
        let (tx, rx) = mpsc::channel();
        self.post(Update::Ask(prompt.into(), tx));
        while !self.stopped() {
            match rx.recv_timeout(Duration::from_millis(80)) {
                Ok(answer) => return answer,
                Err(mpsc::RecvTimeoutError::Disconnected) => break,
                _ => {}
            }
        }
        false
    }
}

fn session(root: &Path, s: &Settings) -> Result<Session> {
    let win = profile(root)?;
    let spec = win["brain"]["model"]
        .as_str()
        .or_else(|| s.get("SIGHTLINE_MODEL"))
        .unwrap_or("deepseek");
    let mut ep = Endpoint::from_settings(s, spec)?;
    ep.effort = win["brain"]["effort"]
        .as_str()
        .unwrap_or_default()
        .to_owned();
    let mut client = Session::new(ep, s.get("SIGHTLINE_MEMORY").unwrap_or("auto").into())?;
    if client.endpoint.model.is_empty() {
        client.discover()?;
    }
    anyhow::ensure!(
        !client.endpoint.model.is_empty(),
        "Choose a model in Settings"
    );
    Ok(client)
}

fn key(s: &Settings, p: &str) -> Result<String> {
    let k = format!("{}_API_KEY", p.to_uppercase());
    s.get(&k)
        .map(String::from)
        .or_else(|| {
            if s.get("SIGHTLINE_USE_SYSTEM_KEYS") == Some("1") {
                std::env::var(&k).ok()
            } else {
                None
            }
        })
        .with_context(|| format!("Set {k} in Settings"))
}

pub fn start(root: PathBuf) -> Bridge {
    let (tx, updates) = mpsc::channel();
    let (send, rx) = mpsc::channel();
    let stop = Arc::new(AtomicBool::new(false));
    let ui = Output {
        tx,
        stop: stop.clone(),
    };
    std::thread::spawn(move || {
        let mut models = sightline_voice::Models::default();
        let mut agent: Option<Agent> = None;
        let mut chat = Chat::default();
        while let Ok(work) = rx.recv() {
            let result =
                std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| -> Result<()> {
                    let s = Arc::new(Settings::open(&root)?);
                    match work {
                        Work::Reset(history) => {
                            chat = history;
                            agent = None;
                        }
                        Work::Task(task) => {
                            if agent.is_none() {
                                let mut client = session(&root, &s)?;
                                if let Ok(cached) = profile(&root)
                                    && let Some(ctx) = cached["brain"]["context_length"].as_u64()
                                {
                                    client.context = ctx;
                                }
                                let mut instructions = String::new();
                                for file in [
                                    "system_override.txt",
                                    "instructions.txt",
                                    "custom_prompt.txt",
                                ] {
                                    if let Ok(extra) = std::fs::read_to_string(root.join(file)) {
                                        instructions.push_str(&extra);
                                        instructions.push('\n');
                                    }
                                }
                                agent = Some(Agent::new(
                                    client,
                                    s.clone(),
                                    chat.clone(),
                                    &instructions,
                                )?);
                            }
                            let agent = agent.as_mut().unwrap();
                            agent.run(&task, &ui, &root)?;
                            chat = agent.chat.clone();
                            ui.post(Update::Finished(chat.clone()));
                        }
                        Work::Discover => ui.post(Update::Models(session(&root, &s)?.models()?)),
                        Work::Listen => {
                            let spec = profile(&root)?["ears"]["model"]
                                .as_str()
                                .or_else(|| s.get("SIGHTLINE_STT"))
                                .unwrap_or("pc:moonshine-tiny")
                                .to_owned();
                            let (p, model) = spec
                                .split_once(':')
                                .context("choose a transcription model")?;
                            let mut vad = sightline_voice::Vad::load(&root)?;
                            ui.status("Listening · Shift+Esc");
                            let timeout = profile(&root)?["mic_minutes"]
                                .as_u64()
                                .unwrap_or(1)
                                .clamp(1, 30);
                            let samples = sightline_voice::record(
                                &mut vad,
                                Duration::from_secs(timeout * 60),
                                || ui.stopped(),
                            )?;
                            anyhow::ensure!(!ui.stopped(), "stopped");
                            let text = if p == "pc" {
                                models.transcribe(&root, &samples)?
                            } else {
                                sightline_voice::transcribe(p, model, &key(&s, p)?, &samples)?
                            };
                            ui.post(Update::Voice(text));
                        }
                        Work::Speak(text) => {
                            let win = profile(&root)?;
                            let spec = win["voice"].as_str().unwrap_or("system");
                            let (p, id) = spec.split_once(':').unwrap_or(("pc", spec));
                            if spec == "system" {
                                sightline_voice::system_speech(&text)?;
                            } else {
                                let (audio, rate) = if p == "pc" {
                                    (models.synthesize(&root, id, &text)?, 24000)
                                } else {
                                    sightline_voice::synthesize(p, id, &key(&s, p)?, &text)?
                                };
                                sightline_voice::play(audio, rate)?;
                            }
                        }
                        Work::Unload => {
                            models.unload();
                            ui.say("step", "Local voice models unloaded");
                        }
                        Work::Delete => {
                            models.delete(&root)?;
                            ui.say("step", "Local model files deleted");
                        }
                        Work::Check => {
                            if let Some(u) = sightline_updater::check()? {
                                ui.post(Update::NewVersion(u));
                            } else {
                                ui.say("step", "Sightline is up to date");
                            }
                        }
                        Work::Install(u) => {
                            u.apply(|n| ui.post(Update::Progress(n)))?;
                            ui.post(Update::Exit);
                        }
                    }
                    Ok(())
                }))
                .unwrap_or_else(|_| Err(anyhow::anyhow!("Unexpected worker error")));
            if let Err(err) = result {
                let msg = if let Ok(s) = Settings::open(&root) {
                    sightline_agent::crash(&root, &s, &err.to_string());
                    s.redact(&err.to_string())
                } else {
                    "Check the settings and encrypted vault".into()
                };
                ui.post(Update::Error(msg));
            }
        }
    });
    Bridge {
        send,
        updates,
        stop,
    }
}
