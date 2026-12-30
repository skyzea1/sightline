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
    Catalog(u64, Catalog),
    Exit,
}
pub enum Query {
    Models(String),
    Speech(String),
    Voices,
}

pub enum Catalog {
    Models(Vec<sightline_net::Model>),
    Speech(Vec<(String, String)>),
    Voices(Vec<(String, String, String)>),
    Failed,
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
    Discover(u64, Query),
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
    let k = catalog::key_name(p);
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

fn context_limit(win: &Value) -> Option<u64> {
    ["context", "context_length"]
        .iter()
        .find_map(|k| win["brain"][*k].as_u64().filter(|n| *n > 0))
}

fn discover(s: &Settings, query: Query) -> Result<Catalog> {
    Ok(match query {
        Query::Models(spec) => {
            let ep = Endpoint::from_settings(s, &spec)?;
            let models = Session::new(ep, "auto".into())?.models()?;
            ensure!(!models.is_empty(), "empty model list");
            Catalog::Models(models)
        }
        Query::Speech(p) => Catalog::Speech(sightline_voice::transcribers(&p, &key(s, &p)?)?),
        Query::Voices => {
            let mut voices = Vec::new();
            for p in ["elevenlabs", "deepgram"] {
                if let Ok(k) = key(s, p)
                    && let Ok(found) = sightline_voice::voices(p, &k)
                {
                    voices.extend(found);
                }
            }
            Catalog::Voices(voices)
        }
    })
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
                                let win = profile(&root)?;
                                if let Some(ctx) = context_limit(&win) {
                                    client.context = ctx;
                                }
                                client.vision = win["brain"]["vision"] != false && s.get("SIGHTLINE_VISION") != Some("never");
                                let mut instructions = String::new();
                                for names in [
                                    &["system_prompt_override.txt", "system_override.txt"][..],
                                    &["custom_instructions.txt", "instructions.txt", "custom_prompt.txt"][..],
                                ] {
                                    if let Some(extra) = names.iter().find_map(|file| std::fs::read_to_string(root.join(file)).ok()) {
                                        instructions.push_str(&extra);
                                        instructions.push('\n');
                                    }
                                }
                                if win["screen_reader"] == true {
                                    instructions.push_str("Describe controls and results in words for a screen reader.\n");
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
                        Work::Discover(generation, query) => {
                            let tx = ui.tx.clone();
                            std::thread::spawn(move || {
                                let result = discover(&s, query).unwrap_or(Catalog::Failed);
                                let _ = tx.send(Update::Catalog(generation, result));
                            });
                        }
                        Work::Listen => {
                            let win = profile(&root)?;
                            let (p, model) = catalog::split(catalog::ears(&win, &s));
                            let mut vad = sightline_voice::Vad::load(&root)?;
                            ui.status("Listening · Shift+Esc");
                            let timeout = win["mic_minutes"].as_u64().unwrap_or(3).min(30);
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
                            let spec = win["voice"].as_str().filter(|s| !s.is_empty()).unwrap_or("af_heart");
                            let (p, id) = catalog::split(spec);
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

#[test]
fn python_profile() {
    let win = json!({"place":[-150,20],"card_wide":480,
        "brain":{"model":"fireworks:accounts/fireworks/models/test","effort":"high","context":131072},
        "ears":{"model":"assemblyai:universal-3-6-pro"},"voice":"aai:aai-carrie",
        "speaker":true,"subtitles":false,"screen_reader":true,"mic_minutes":0});
    let (provider, id) = catalog::split(win["voice"].as_str().unwrap());
    assert_eq!(id, "aai-carrie");
    assert_eq!(catalog::key_name(provider), "ASSEMBLYAI_API_KEY");
    assert_eq!(catalog::key_name("sm"), "SPEECHMATICS_API_KEY");
    assert_eq!(catalog::key_name("dg"), "DEEPGRAM_API_KEY");
    assert_eq!(catalog::key_name("google"), "GEMINI_API_KEY");
    assert_eq!(context_limit(&win), Some(131072));
    assert_eq!(
        context_limit(&json!({"brain":{"context_length":65536}})),
        Some(65536)
    );
    assert_eq!(catalog::transcribers(provider)[0].0, "universal-3-6-pro");
}
