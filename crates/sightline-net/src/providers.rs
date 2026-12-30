use crate::cache::context;
use anyhow::{Context, Result, ensure};
use regex::Regex;
use serde_json::{Value, json};
use sightline_secrets::Settings;
use std::sync::LazyLock;

pub struct Provider {
    pub id: &'static str,
    pub url: &'static str,
    pub key: &'static str,
    pub model: &'static str,
}
pub const PROVIDERS: &[Provider] = &[
    Provider {
        id: "deepseek",
        url: "https://api.deepseek.com",
        key: "DEEPSEEK_API_KEY",
        model: "deepseek-flash",
    },
    Provider {
        id: "openrouter",
        url: "https://openrouter.ai/api/v1",
        key: "OPENROUTER_API_KEY",
        model: "deepseek/deepseek-v4.1-flash-1214",
    },
    Provider {
        id: "openai",
        url: "https://api.openai.com/v1",
        key: "OPENAI_API_KEY",
        model: "gpt-6-luna",
    },
    Provider {
        id: "codex",
        url: "",
        key: "",
        model: "default",
    },
    Provider {
        id: "anthropic",
        url: "https://api.anthropic.com/v1",
        key: "ANTHROPIC_API_KEY",
        model: "claude-haiku-5-5",
    },
    Provider {
        id: "gemini",
        url: "https://generativelanguage.googleapis.com/v1beta/openai",
        key: "GEMINI_API_KEY",
        model: "gemini-3.5-flash-lite",
    },
    Provider {
        id: "moonshot",
        url: "https://api.moonshot.ai/v1",
        key: "MOONSHOT_API_KEY",
        model: "kimi-k3.2-flash",
    },
    Provider {
        id: "fireworks",
        url: "https://api.fireworks.ai/inference/v1",
        key: "FIREWORKS_API_KEY",
        model: "",
    },
    Provider {
        id: "groq",
        url: "https://api.groq.com/openai/v1",
        key: "GROQ_API_KEY",
        model: "",
    },
    Provider {
        id: "ollama",
        url: "http://127.0.0.1:11434/v1",
        key: "",
        model: "",
    },
    Provider {
        id: "lmstudio",
        url: "http://127.0.0.1:1234/v1",
        key: "",
        model: "",
    },
    Provider {
        id: "custom",
        url: "",
        key: "SIGHTLINE_API_KEY",
        model: "",
    },
];

#[derive(Clone)]
pub struct Endpoint {
    pub name: String,
    pub url: String,
    pub model: String,
    pub mode: String,
    pub effort: String,
    pub key: String,
    pub responses: bool,
}
impl Endpoint {
    pub fn from_settings(s: &Settings, spec: &str) -> Result<Self> {
        let (name, model) = spec.split_once(':').unwrap_or((spec, ""));
        let p = PROVIDERS
            .iter()
            .find(|p| p.id == name)
            .context("unknown provider")?;
        let key = s
            .get(p.key)
            .map(str::to_string)
            .or_else(|| {
                if !p.key.is_empty() && s.get("SIGHTLINE_USE_SYSTEM_KEYS") == Some("1") {
                    std::env::var(p.key).ok()
                } else {
                    None
                }
            })
            .unwrap_or_default();
        let mut ep = Self {
            name: name.into(),
            url: p.url.into(),
            key,
            model: if model.is_empty() { p.model } else { model }.into(),
            mode: "auto".into(),
            effort: String::new(),
            responses: name == "openai",
        };
        if name == "custom" {
            ep.url = s
                .get("SIGHTLINE_BASE_URL")
                .unwrap_or_default()
                .trim_end_matches('/')
                .into();
            ep.mode = s.get("SIGHTLINE_CACHE_MODE").unwrap_or("clean").into();
            if let Some(raw) = s.get("SIGHTLINE_CUSTOM_PROVIDERS") {
                for row in serde_json::from_str::<Vec<Value>>(raw)? {
                    let url = row["base_url"]
                        .as_str()
                        .or_else(|| row["url"].as_str())
                        .unwrap_or_default()
                        .trim_end_matches('/');
                    if !url.is_empty() && (ep.url.is_empty() || url == ep.url) {
                        ep.url = url.into();
                        if let Some(key) = row["api_key"].as_str() {
                            ep.key = key
                                .strip_prefix("vault:")
                                .map(|k| s.get(k).unwrap_or_default())
                                .unwrap_or(key)
                                .into();
                        }
                        ep.mode = row["cache_mode"].as_str().unwrap_or("clean").into();
                        ep.responses = row["api"] == "responses";
                        break;
                    }
                }
            }
        }
        if !matches!(name, "codex" | "custom") && !p.key.is_empty() {
            ensure!(!ep.key.is_empty(), "missing {}", p.key);
        }
        if name != "codex" {
            let url = reqwest::Url::parse(&ep.url)?;
            ensure!(
                url.scheme() == "https"
                    || (url.scheme() == "http"
                        && matches!(url.host_str(), Some("127.0.0.1" | "localhost" | "[::1]"))),
                "use HTTPS for remote endpoints"
            );
        }
        Ok(ep)
    }
}

const EFFORTS: &[&str] = &["none", "minimal", "low", "medium", "high", "xhigh", "max"];
pub fn nearest<'a>(effort: &str, levels: &'a [String]) -> &'a str {
    let rank = |s: &str| EFFORTS.iter().position(|&x| x == s).unwrap_or(0);
    let wanted = rank(effort);
    levels
        .iter()
        .min_by_key(|s| {
            let n = rank(s);
            (n > wanted, n.abs_diff(wanted))
        })
        .map_or("", String::as_str)
}
pub fn levels_of(p: &str, model: &str) -> Vec<String> {
    static PLAIN: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(r"(?:^|/)(?:gpt-4o|gpt-4\.1|gpt-4-turbo|gpt-3\.5|chatgpt-4o|llama-?v?3|llama-?2|mixtral|mistral-(?:7b|small|large|nemo)|gemma-?2|phi-?3|gemini-1\.5)").unwrap()
    });
    let m = model.to_lowercase();
    let has = |names: &[&str]| names.iter().any(|&n| m.contains(n));
    if PLAIN.is_match(&m)
        || has(&["qwen2.5", "qwen2p5", "gemini-2.0-flash"]) && !has(&["qwq", "think", "reason"])
    {
        return vec![];
    }
    let list = match p {
        "codex" | "anthropic" => "",
        "deepseek" => "none low high max",
        "openai" if has(&["o1", "o3", "o4"]) => "low medium high",
        "openai" => "none low medium high xhigh",
        "gemini" if m.contains("2.5") => "none low medium high",
        "gemini" if m.contains("gemini-4") => "low medium high",
        "gemini" => "minimal low medium high",
        "moonshot" if has(&["kimi-k", "kimik", "thinking", "reason"]) => "low high max",
        "moonshot" => "",
        "fireworks" => "none low medium high xhigh max",
        "groq"
            if !has(&[
                "r1", "qwq", "qwen3", "gpt-oss", "reason", "think", "compound",
            ]) =>
        {
            ""
        }
        _ => "none low medium high",
    };
    list.split_whitespace().map(str::to_owned).collect()
}

pub fn switches(p: &str, effort: &str) -> Value {
    match (p, effort) {
        ("deepseek", "none" | "") => json!({"thinking":{"type":"disabled"}}),
        ("deepseek", _) => json!({"thinking":{"type":"enabled"},"reasoning_effort":effort}),
        ("openrouter", "none" | "") => json!({"reasoning":{"enabled":false}}),
        ("openrouter", _) => json!({"reasoning":{"effort":effort}}),
        ("anthropic", _) | (_, "") => json!({}),
        _ => json!({"reasoning_effort":effort}),
    }
}

#[derive(Debug)]
pub struct Model {
    pub id: String,
    pub title: String,
    pub context: u64,
    pub efforts: Vec<String>,
}
impl Model {
    pub fn from_row(p: &str, row: &Value) -> Option<Self> {
        let id = row["id"].as_str().or_else(|| row["model"].as_str())?;
        let mut efforts: Vec<_> = row["supported_efforts"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(Value::as_str)
            .filter(|e| EFFORTS.contains(e))
            .map(str::to_owned)
            .collect();
        if efforts.is_empty() {
            efforts = levels_of(p, id);
        }
        Some(Self {
            id: id.into(),
            title: row["name"]
                .as_str()
                .unwrap_or(id.trim_start_matches("accounts/fireworks/models/"))
                .into(),
            context: context(p, id, row),
            efforts,
        })
    }
}
