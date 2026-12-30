use super::*;
use sightline_net::PROVIDERS;
const HELP: &[&str] = &[
    "Vision screenshots:\nWhen needed: Only sends screenshots when Sightline cannot read a button or page (saves cost).\nAlways: Sends a screenshot on every step (higher accuracy, uses more tokens).\nNever: Reads screen text and buttons only, without sending screenshots.",
    "Instruction prompt:\nAuto: Picks short or full instructions based on your model's size.\nShort / Full: Force compact or detailed instructions for every model.\nCustom rules: View the built-in prompt or add your own personal instructions.",
    "Chat memory:\nAuto: Automatically matches your chosen model's full context limit.\nPresets / Custom: Set a manual token limit (e.g. 64k, 128k, 200k) to control API cost.\nCompaction: Summarizes older turns automatically once memory reaches 88% full.",
    "Free fallback models:\nOn: If a free OpenRouter model is busy, automatically switches to free Google Gemma backups.\nOff: Only uses the exact model you selected.",
    "Adaptive vision FPS:\nOn: Sends live screen updates up to 3 times per second during fast tasks (uses more tokens).\nOff: Only checks the screen between steps (recommended for everyday use).",
    "Idle screen sampling:\nOn: Watches the active window locally while idle so visual reactions start faster.\nOff: Saves CPU and RAM when you are not running a task (recommended).\nPrivacy: Idle frames stay in memory only and are never uploaded.",
    "Custom endpoint URL:\nPurpose: Connect Sightline to any custom OpenAI-compatible server (e.g. https://host/v1).\nUsage: Click to set, edit, or clear your custom server address.",
    "Custom endpoint API key:\nPurpose: Key used to sign in to your custom server URL.\nSecurity: Stored encrypted on your PC, never in plain text.",
    "Custom cache mode:\nClean: Standard request with no extra headers (safest for Ollama, LM Studio, vLLM, and relays).\nAuto: Detects the provider automatically from the URL.\nAnthropic / Fireworks: Sends vendor-specific prompt caching hints for compatible relays.",
    "Local AI models:\nOverview: View memory and disk usage for offline speech-to-text and voice models.\nUnload: Free RAM right away without deleting downloaded files.\nDelete: Remove local model files from disk completely.",
    "Mouse cursor:\nDual cursor (Strict): Works 100% in the background with your 2nd virtual cursor and never steals your real mouse or focus.\nKeep mine: Tries background UIA and PostMessage first, and only snaps your mouse back as a last resort when idle.\nSnap-back only: Always clicks visually, then returns your mouse right away.\nNormal: Visibly moves your mouse cursor across the screen to click.",
    "Virtual ghost cursor:\nOn: Glides a Mirage ghost pointer and ripple across targets where Sightline clicks or types without touching your mouse.\nOff: Runs silently in the background with no cursor animation.",
    "Ghost cursor name tag:\nOn: Shows a small 'Sightline' badge next to the virtual ghost cursor so you can tell it apart from your real mouse.\nOff: Shows only the gliding Mirage ghost cursor without a text label.",
    "Glow controlled window:\nOn: Frames the app Sightline is currently controlling with a subtle pulsing cyan-to-violet glow border (click-through and invisible to screenshots).\nOff: Hides the active window border glow.",
    "Session stats bar:\nOn: Shows turns, speed (tok/s), token usage, cache hit %, and context used at the bottom of the card.\nOff: Hides the bottom stats bar for a cleaner look.",
    "Sightline data folder:\nSettings: Stores your preferences, window layout, and encrypted API key vault.\nHistory & Models: Stores saved chats, logs, and optional offline speech/voice models.",
    "Prompt editor:\nBuilt-in: Read the default instructions Sightline follows.\nCustom rules: Add extra rules that always apply to your tasks.\nOverride: Replace the full system prompt if you want complete control.",
    "Moonshine Tiny (Offline Speech-to-Text):\nSize: About 28 MB on disk; runs 100% on your PC with no API key.\nMemory: Automatically unloads from RAM when you switch Transcription to a cloud API.",
    "Kokoro (Offline Neural Voices):\nSize: About 110 MB on disk; natural voices running 100% on your PC.\nMemory: Automatically unloads from RAM when you switch Voice to Built-in or a cloud voice.",
];
const MAIN_HELP: [&str; 17] = [
    "Provider:\nService: Choose who answers your questions and runs tasks.",
    "Model:\nAvailable models: Choose a model from your provider or enter its full name.\nThinking effort: Choose how much time it can spend reasoning.",
    "Transcription:\nService: Choose who turns your speech into text.\nThis PC: Keep recordings on this computer with Moonshine.",
    "Transcription model:\nSpeech recognition: Choose a model from your transcription service.",
    "Voice:\nBuilt-in: Use the Windows voice.\nCloud: Send answers to a voice service.\nLocal: Download Kokoro to speak on this PC.",
    "Turn the mic off when quiet:\nMinutes: Choose how long the microphone waits for speech.\nNever: Keep listening until you stop it.",
    "Subtitles when I ask something:\nOn: Show answers in the chat.\nOff: Keep the chat closed until you open it.",
    "Screen reader support:\nOn: Read answers aloud for easier access.\nOff: Follow the speaker setting.",
    "Advanced & API settings:\nOptions: Change how Sightline sees and controls apps, or manage your API keys.",
    "Check for updates:\nVersion: Check for a newer Windows build before installing it.",
    "Microphone:\nOn: Listen for your request.\nOff: Stop listening.",
    "Speak the answers:\nOn: Read answers in your chosen voice.\nOff: Keep answers on screen.",
    "Show / Hide the chat:\nChat: Open the conversation below the bar or hide it.",
    "New chat:\nStart over: Begin a conversation without the previous messages.",
    "Chat history:\nSaved chats: Reopen a conversation from this PC.",
    "Move back to the top centre:\nPosition: Return the bar to the top centre of the screen.",
    "Close Sightline:\nQuit: Stop Sightline and remove its tray icon.\nHide: Use × on the bar to keep Sightline running.",
];
const KEY_HELP: &str = "API keys:\nSaved: A key is available for this provider.\nSet key: Enter a key to save it in your encrypted vault.";
const SYSTEM_KEYS: &str = "Use PC system keys:\nOn: Use keys from your Windows account when the vault has no key.\nOff: Only use the encrypted vault.";
use catalog::{MINUTES, STT, VOICES, key_name, title as provider_title};
use sightline_net::providers::{canonical, model_title};
use worker::{Catalog, Query};

const KEY_PROVIDERS: &[&str] = &[
    "openai",
    "anthropic",
    "fireworks",
    "deepseek",
    "openrouter",
    "gemini",
    "moonshot",
    "groq",
    "mistral",
    "assemblyai",
    "speechmatics",
    "deepgram",
    "elevenlabs",
    "sightline",
];

const ADV: &[(&str, &str, &str)] = &[
    ("Vision screenshots", "VISION", "auto|always|never"),
    ("Instruction prompt", "PROMPT", "auto|compact|full"),
    ("Chat memory", "MEMORY", "auto|64000|128000|200000|450000"),
    ("Free fallback models", "BACKUPS", "0|1"),
    ("Adaptive vision FPS", "ADAPTIVE_FPS", "0|1"),
    ("Idle screen sampling", "IDLE_FPS", "0|1"),
    ("Use PC system keys", "USE_SYSTEM_KEYS", "0|1"),
    ("Custom endpoint URL", "BASE_URL", ""),
    ("Custom endpoint API key", "API_KEY", ""),
    (
        "Custom cache mode",
        "CACHE_MODE",
        "clean|auto|anthropic|fireworks",
    ),
    ("Local models (STT & TTS)", "LOCAL", ""),
    ("Mouse cursor", "CURSOR_MODE", "dual|keep|snap|glide"),
    ("Show virtual cursor in UIA mode", "GHOST_CURSOR", "1|0"),
    ("Ghost cursor name tag", "GHOST_LABEL", "1|0"),
    ("Glow controlled window", "WINDOW_GLOW", "1|0"),
    ("Show session stats", "SHOW_STATS", "1|0"),
    ("Open data folder", "FOLDER", ""),
];

pub fn card_height(rows: usize, main: bool, stats: bool) -> f32 {
    let top = if main { 6. } else { 34. };
    let bottom = if stats { 40. } else { 6. };
    top + rows as f32 * 32. + 4. + bottom
}

fn on(b: bool) -> &'static str {
    if b { "On" } else { "Off" }
}
fn row(s: &str, value: &str, info: &str) -> Row {
    Row {
        label: s.into(),
        detail: value.into(),
        info: info.into(),
    }
}
pub fn choice(w: &Value) -> &str {
    w["brain"]["model"].as_str().unwrap_or("deepseek")
}
impl App {
    fn discover(&mut self, query: Query) {
        self.discovery = self.discovery.wrapping_add(1);
        self.send(Work::Discover(self.discovery, query));
    }

    pub fn open_models(&mut self) {
        let spec = choice(&self.win);
        let (p, id) = spec.split_once(':').unwrap_or((spec, ""));
        let p = canonical(p);
        let default = PROVIDERS
            .iter()
            .find(|entry| entry.id == p)
            .map_or("", |entry| entry.model);
        let fallback: &[&str] = match p {
            "fireworks" => &[
                "accounts/fireworks/models/llama-v3p3-70b-instruct",
                "accounts/fireworks/models/deepseek-v3p1",
            ],
            "groq" => &["llama-3.3-70b-versatile", "llama-3.1-8b-instant"],
            "openrouter" => &[
                "google/gemma-4-31b-it:free",
                "google/gemma-4-26b-a4b-it:free",
            ],
            _ => &[],
        };
        for name in [id, default].into_iter().chain(fallback.iter().copied()) {
            if !name.is_empty()
                && !self.models.iter().any(|m| m.id == name)
                && let Some(m) = sightline_net::Model::from_row(p, &json!({"id":name}))
            {
                self.models.push(m);
            }
        }
        self.discover(Query::Models(spec.to_owned()));
        self.menu("Model");
    }

    pub fn open_transcribers(&mut self) {
        if self.stt_provider.is_empty() {
            self.stt_provider = catalog::split(catalog::ears(&self.win, &self.settings))
                .0
                .to_owned();
        }
        let p = self.stt_provider.as_str();
        self.transcribers = catalog::transcribers(p)
            .iter()
            .map(|&(id, name)| (id.into(), name.into()))
            .collect();
        let (current, id) = catalog::split(catalog::ears(&self.win, &self.settings));
        if p == current && !self.transcribers.iter().any(|(key, _)| key == id) {
            self.transcribers.push((
                id.into(),
                self.win["ears"]["title"].as_str().unwrap_or(id).into(),
            ));
        }
        if matches!(p, "openai" | "groq" | "openrouter" | "mistral") {
            self.discover(Query::Speech(p.to_owned()));
        }
        self.menu("Transcription Model");
    }

    pub fn open_voices(&mut self) {
        if self.voices.is_empty() {
            self.voices = VOICES
                .iter()
                .map(|&(id, name, kind)| (id.into(), name.into(), kind.into()))
                .collect();
        }
        self.discover(Query::Voices);
        self.menu("Voice");
    }

    pub fn apply_catalog(&mut self, list: Catalog) {
        match list {
            Catalog::Models(found) if matches!(self.page.as_str(), "Model" | "Thinking effort") => {
                self.models = found;
                if self.page == "Thinking effort" {
                    self.menu("Thinking effort");
                } else {
                    self.menu("Model");
                }
            }
            Catalog::Speech(found) if self.page == "Transcription Model" => {
                for (id, name) in found {
                    if !self.transcribers.iter().any(|v| v.0 == id) {
                        self.transcribers.push((id, name));
                    }
                }
                self.menu("Transcription Model");
            }
            Catalog::Voices(found) if self.page == "Voice" && !found.is_empty() => {
                for entry in found {
                    if !self.voices.iter().any(|v| v.0 == entry.0) {
                        self.voices.push(entry);
                    }
                }
                self.menu("Voice");
            }
            Catalog::Failed if self.page == "Model" => {
                self.card
                    .set_heading("Model · Using saved and built-in choices".into());
            }
            _ => {}
        }
    }

    pub fn menu(&mut self, page: &str) {
        self.dismiss();
        self.page = page.into();
        self.card.set_chat(page == "Chat");
        self.card.set_heading(if page == "Chat" {
            "Sightline".into()
        } else {
            page.into()
        });
        self.card.invoke_reset_scroll();
        let window = &self.win;
        let name = choice(window);
        let (provider, model) = name.split_once(':').unwrap_or((name, ""));
        let provider = canonical(provider);
        let model = if model.is_empty() {
            PROVIDERS
                .iter()
                .find(|p| p.id == provider)
                .map_or("", |p| p.model)
        } else {
            model
        };
        let (stt, id) = catalog::split(catalog::ears(window, &self.settings));
        let stt_model = window["ears"]["title"]
            .as_str()
            .filter(|v| !v.is_empty())
            .or_else(|| {
                catalog::transcribers(stt)
                    .iter()
                    .find(|v| v.0 == id)
                    .map(|v| v.1)
            })
            .unwrap_or(id);
        let voice = window["voice"].as_str().unwrap_or("af_heart");
        let voice_name = self
            .voices
            .iter()
            .find(|v| v.0 == voice)
            .map_or_else(|| catalog::voice_title(voice), |v| &v.1);
        let minutes = window["mic_minutes"].as_u64().unwrap_or(3);
        let info = |k: &str| {
            if self.settings.get(k).is_some() {
                "Saved"
            } else {
                "Set key"
            }
        };
        let rows = match page {
            "Settings" => vec![
                row("Provider", provider_title(provider), ""),
                row(
                    "Model",
                    model_title(
                        window["brain"]["title"]
                            .as_str()
                            .filter(|v| !v.is_empty())
                            .unwrap_or(model),
                    ),
                    "",
                ),
                row("Transcription", provider_title(stt), ""),
                row("Model", stt_model, ""),
                row("Voice", voice_name, ""),
                row(
                    "Turn the mic off when quiet",
                    &if minutes == 0 {
                        "Never".into()
                    } else {
                        format!("{minutes} min")
                    },
                    "",
                ),
                row(
                    "Subtitles when I ask something",
                    on(window["subtitles"].as_bool().unwrap_or(true)),
                    "",
                ),
                row(
                    "Screen reader support",
                    on(window["screen_reader"].as_bool().unwrap_or(false)),
                    "",
                ),
                row("Advanced & API settings", "›", ""),
                row("Check for updates", sightline_types::VERSION, ""),
                row("Microphone", on(self.bar.get_mic()), ""),
                row("Speak the answers", on(self.bar.get_speaker()), ""),
                row("Show / Hide the chat", "", ""),
                row("New chat", "", ""),
                row("Chat history", "›", ""),
                row("Move back to the top centre", "", ""),
                row("Close Sightline", "", ""),
            ],
            "Advanced & API settings" => ADV
                .iter()
                .enumerate()
                .map(|(i, (label, name, choices))| {
                    let key = format!("SIGHTLINE_{name}");
                    let v = self
                        .settings
                        .get(&key)
                        .unwrap_or_else(|| choices.split('|').next().unwrap_or_default());
                    let help = if i == 6 {
                        SYSTEM_KEYS
                    } else {
                        HELP[if i > 6 { i - 1 } else { i }]
                    };
                    row(
                        label,
                        match v {
                            "0" => "Off",
                            "1" => "On",
                            "dual" => "Dual cursor (Strict)",
                            "keep" => "Keep mine",
                            "glide" => "Normal",
                            "snap" => "Snap-back only",
                            _ if *name == "API_KEY" => info(&key),
                            _ if *name == "BASE_URL" && !v.is_empty() => "Saved",
                            _ => v,
                        },
                        help,
                    )
                })
                .collect(),
            "Provider" => PROVIDERS
                .iter()
                .map(|p| {
                    row(
                        provider_title(p.id),
                        if p.key.is_empty() { "" } else { info(p.key) },
                        "",
                    )
                })
                .collect(),
            "Model" => {
                let mut rows = vec![
                    row("Enter model name", model_title(model), ""),
                    row(
                        "Thinking effort",
                        window["brain"]["effort"].as_str().unwrap_or("Auto"),
                        "",
                    ),
                    row("Refresh available models", "", ""),
                ];
                rows.extend(
                    self.models
                        .iter()
                        .map(|m| row(&m.title, &format!("{}k", m.context / 1000), "")),
                );
                rows
            }
            "Thinking effort" => {
                let list = self
                    .models
                    .iter()
                    .find(|m| m.id == model)
                    .map(|m| m.efforts.clone())
                    .or_else(|| serde_json::from_value(window["brain"]["levels"].clone()).ok())
                    .unwrap_or_else(|| sightline_net::providers::levels_of(provider, model));
                let mut rows = vec![row("Auto", "", "")];
                rows.extend(list.iter().map(|v| row(v, "", "")));
                rows
            }
            "Transcription" => STT
                .iter()
                .map(|p| {
                    row(
                        provider_title(p),
                        if *p == "pc" {
                            "Offline"
                        } else {
                            info(&key_name(p))
                        },
                        "",
                    )
                })
                .collect(),
            "Transcription Model" => self
                .transcribers
                .iter()
                .map(|(key, name)| {
                    row(
                        name,
                        if stt == self.stt_provider && key == id {
                            "✓"
                        } else {
                            ""
                        },
                        "",
                    )
                })
                .collect(),
            "Voice" => self
                .voices
                .iter()
                .map(|(spec, name, kind)| {
                    let (p, _) = catalog::split(spec);
                    let suffix = if catalog::split(voice) == catalog::split(spec) {
                        " ✓"
                    } else if p != "pc" && self.settings.get(&key_name(p)).is_none() {
                        " (Add key)"
                    } else {
                        ""
                    };
                    row(name, &format!("{kind}{suffix}"), "")
                })
                .collect(),
            "API keys" => KEY_PROVIDERS
                .iter()
                .map(|p| row(provider_title(p), info(&key_name(p)), KEY_HELP))
                .collect(),
            "Chat history" => {
                self.history = std::fs::read_dir(self.root.join("chats"))
                    .into_iter()
                    .flatten()
                    .flatten()
                    .filter_map(|e| Chat::load(&e.path()).ok())
                    .collect();
                self.history.sort_by(|a, b| b.ts.total_cmp(&a.ts));
                self.history
                    .iter()
                    .map(|c| row(&c.title, &c.updated, ""))
                    .collect()
            }
            "Local models" => vec![
                row("Unload from RAM", "", HELP[17]),
                row("Delete files from disk", "", HELP[18]),
                row("Trim RAM", "", ""),
            ],
            "Instruction prompt" => vec![
                row("Select prompt", "›", HELP[1]),
                row("Edit custom instructions", "", HELP[16]),
                row("Reset custom instructions", "", ""),
            ],
            "Chat memory" => [
                "Auto (Follow model context)",
                "64k",
                "128k",
                "200k",
                "450k",
                "Custom",
            ]
            .iter()
            .map(|s| row(s, "", ""))
            .collect(),
            "Mouse cursor" => [
                "Dual cursor (Strict — never steal)",
                "Keep mine",
                "Snap-back only",
                "Normal",
            ]
            .iter()
            .map(|s| row(s, "", ""))
            .collect(),
            "Microphone timeout" => MINUTES
                .iter()
                .map(|&m| {
                    let label = if m == 0 {
                        "Never".to_owned()
                    } else {
                        format!("After {m} minutes")
                    };
                    row(&label, if minutes == m { "✓" } else { "" }, "")
                })
                .collect(),
            _ => vec![],
        };
        let mut rows = rows;
        if page == "Settings" {
            for (item, tip) in rows.iter_mut().zip(MAIN_HELP) {
                item.info = tip.into();
            }
        }
        if page == "Advanced & API settings" {
            rows.push(row("API keys", "›", KEY_HELP));
        }
        self.rows = rows;
        self.card
            .set_rows(std::rc::Rc::new(slint::VecModel::from(self.rows.clone())).into());
        self.card
            .set_stats(self.settings.get("SIGHTLINE_SHOW_STATS") != Some("0"));

        self.show_card();
    }

    pub fn choose(&mut self, i: usize) -> Result<()> {
        if self.rows.len() <= i {
            return Ok(());
        }
        let title = self.rows[i].label.to_string();
        let current = choice(&self.win)
            .split(':')
            .next()
            .unwrap_or("deepseek")
            .to_owned();
        match self.page.as_str() {
            "Settings" => match i {
                0 => self.menu("Provider"),
                1 => self.open_models(),
                2 => self.menu("Transcription"),
                3 => {
                    self.stt_provider.clear();
                    self.open_transcribers();
                }
                4 => self.open_voices(),
                5 => self.menu("Microphone timeout"),
                6 | 7 => {
                    let k = if i == 6 { "subtitles" } else { "screen_reader" };
                    self.win[k] = json!(!self.win[k].as_bool().unwrap_or(i == 6));
                    self.persist()?;
                    self.menu("Settings");
                }
                8 => self.menu("Advanced & API settings"),
                9 => self.send(Work::Check),
                10 => self.action("mic")?,
                11 => self.action("speaker")?,
                12 => self.action("chat")?,
                13 => self.action("new")?,
                14 => self.menu("Chat history"),
                15 => {
                    self.hide_card();
                    self.home();
                }
                16 => self.action("exit")?,
                _ => {}
            },
            "Provider" => {
                let p = &PROVIDERS[i];
                self.models.clear();
                if canonical(&current) != p.id {
                    self.win["brain"] = json!({"model":format!("{}:{}",p.id,p.model)});
                }
                self.changed()?;
                if !p.key.is_empty()
                    && self.settings.get(p.key).is_none()
                    && !matches!(p.id, "custom")
                {
                    self.edit(p.key);
                } else {
                    self.open_models();
                }
            }
            "Model" => match i {
                0 => self.edit("model"),
                1 => self.menu("Thinking effort"),
                2 => self.open_models(),
                _ => {
                    let m = &self.models[i - 3];
                    let effort = self.win["brain"]["effort"]
                        .as_str()
                        .filter(|s| !s.is_empty())
                        .map(|s| sightline_net::providers::nearest(s, &m.efforts))
                        .unwrap_or_default();
                    self.win["brain"] = json!({"model":format!("{current}:{}",m.id),"title":m.title,
                        "context":m.context,"context_length":m.context,"levels":m.efforts,"effort":effort});
                    self.changed()?;
                    self.menu("Settings");
                }
            },
            "Thinking effort" => {
                self.win["brain"]["effort"] = if i == 0 { Value::Null } else { json!(title) };
                self.changed()?;
                self.menu("Settings");
            }
            "Transcription" => {
                let p = STT[i];
                self.stt_provider = p.to_owned();
                let key = key_name(p);
                if p != "pc" && self.settings.get(&key).is_none() {
                    self.edit(&key);
                } else {
                    self.open_transcribers();
                }
            }
            "Transcription Model" => {
                let (id, name) = &self.transcribers[i];
                let spec = format!("{}:{id}", self.stt_provider);
                self.win["ears"] = json!({"model":spec,"title":name});
                if self.win["stt"].is_string() {
                    self.win["stt"] = json!(spec);
                }
                self.persist()?;
                self.menu("Settings");
            }
            "Voice" => {
                let spec = &self.voices[i].0;
                let (p, _) = catalog::split(spec);
                let key = key_name(p);
                if p != "pc" && self.settings.get(&key).is_none() {
                    self.edit(&key);
                } else {
                    self.win["voice"] = json!(spec);
                    self.persist()?;
                    self.menu("Settings");
                }
            }
            "API keys" => self.edit(&key_name(KEY_PROVIDERS[i])),
            "Microphone timeout" => {
                self.win["mic_minutes"] = json!(MINUTES[i]);
                self.persist()?;
                self.menu("Settings");
            }
            "Chat history" => {
                self.chat = self.history[i].clone();
                self.reset();
                self.menu("Chat");
            }
            "Local models" => match i {
                1 => self.ask(
                    "Delete downloaded Moonshine and Kokoro files?",
                    Pending::Delete,
                ),
                _ => self.send(Work::Unload),
            },
            "Mouse cursor" => {
                self.set(
                    "SIGHTLINE_CURSOR_MODE",
                    ["dual", "keep", "snap", "glide"][i],
                )?;
                self.menu("Advanced & API settings");
            }
            "Instruction prompt" => match i {
                0 => self.cycle(1)?,
                1 => self.edit("instructions"),
                _ => self.ask("Reset your custom instructions?", Pending::Reset),
            },
            "Chat memory" => {
                if i == 5 {
                    self.edit("SIGHTLINE_MEMORY")
                } else {
                    self.set(
                        "SIGHTLINE_MEMORY",
                        ["auto", "64000", "128000", "200000", "450000"][i],
                    )?;
                    self.menu("Advanced & API settings");
                }
            }
            "Advanced & API settings" => match i {
                1 => self.menu("Instruction prompt"),
                2 => self.menu("Chat memory"),
                7 => self.edit("SIGHTLINE_BASE_URL"),
                8 => self.edit("SIGHTLINE_API_KEY"),
                10 => self.menu("Local models"),
                11 => self.menu("Mouse cursor"),
                16 => {
                    std::process::Command::new("explorer.exe")
                        .arg(&self.root)
                        .spawn()?;
                }
                17 => self.menu("API keys"),
                _ => self.cycle(i)?,
            },
            _ => {}
        }
        Ok(())
    }
    fn cycle(&mut self, i: usize) -> Result<()> {
        let (_, k, choices) = ADV[i];
        let key = format!("SIGHTLINE_{k}");
        let values: Vec<_> = choices.split('|').collect();
        let pos = values
            .iter()
            .position(|&x| Some(x) == self.settings.get(&key))
            .unwrap_or_default();
        self.set(&key, values[(pos + 1) % values.len()])?;
        self.menu("Advanced & API settings");
        Ok(())
    }
}
#[test]
fn structured_help() {
    for s in HELP
        .iter()
        .chain(&MAIN_HELP)
        .chain([&SYSTEM_KEYS, &KEY_HELP])
    {
        let mut lines = s.lines();
        assert!(lines.next().unwrap().ends_with(':'));
        assert!(lines.all(|line| line.contains(": ")), "{s}");
    }
}
