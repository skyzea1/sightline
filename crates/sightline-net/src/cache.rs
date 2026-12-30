use regex::Regex;
use reqwest::header::HeaderMap;
use serde_json::{Value, json};
use std::{
    collections::{BTreeMap, HashMap},
    sync::LazyLock,
    time::Duration,
};

pub const HIGH_WATER_RATIO: f64 = 0.88;
pub const UNCHANGED: &str =
    "[Screen & controls unchanged from previous step — refer to the last observation above]";

pub fn number(v: &Value) -> u64 {
    v.as_u64().or_else(|| v.as_str()?.parse().ok()).unwrap_or(0)
}
pub fn context(provider: &str, model: &str, row: &Value) -> u64 {
    for path in [
        "/context_length",
        "/max_model_len",
        "/context_window",
        "/contextWindow",
        "/maxContextTokens",
        "/input_token_limit",
        "/max_input_tokens",
        "/num_ctx",
        "/top_provider/context_length",
        "/details/context_length",
        "/parameters/num_ctx",
    ] {
        if let Some(n) = row.pointer(path).map(number).filter(|&n| n >= 4096) {
            return n;
        }
    }
    static TABLE: LazyLock<Vec<(Regex, u64)>> = LazyLock::new(|| {
        vec![(Regex::new(r"(?i)gemini-(?:2\.5|2\.0|3\.|1\.5)").unwrap(),1_048_576),
(Regex::new(r"(?i)gpt-4\.1").unwrap(),1_047_576),
(Regex::new(r"(?i)llama-?4-?scout").unwrap(),1_000_000),
(Regex::new(r"(?i)gpt-[56]|codex").unwrap(),400_000),
(Regex::new(r"(?i)kimi-k(?:2\.5|3)|qwen3-(?:235b|coder)").unwrap(),262_144),
(Regex::new(r"(?i)claude-|o1(?:-|$)|o3(?:-|$)|o4-mini").unwrap(),200_000),
(Regex::new(r"(?i)deepseek-|kimi-k2|moonshot-v1-128k|gpt-4o|llama-?3\.[123]|llama-?4|qwen|gemma-?[34]|mistral-large").unwrap(),131_072),
(Regex::new(r"(?i)moonshot-v1-32k|mistral-small").unwrap(),32_768),
(Regex::new(r"(?i)moonshot-v1-8k").unwrap(),8_192),]
    });
    TABLE
        .iter()
        .find(|(r, _)| r.is_match(model))
        .map(|(_, n)| *n)
        .unwrap_or(match provider {
            "gemini" => 1_048_576,
            "anthropic" => 200_000,
            _ => 128_000,
        })
}

pub fn budget(cap: u64, memory: &str) -> u64 {
    let cap = if cap == 0 { 128000 } else { cap };
    let automatic = cap - (cap / 10).min(16384);
    let raw = memory.trim().to_lowercase();
    let n = raw
        .trim_end_matches('k')
        .parse::<u64>()
        .unwrap_or(0)
        .saturating_mul(if raw.ends_with('k') { 1000 } else { 1 });
    if n == 0 {
        automatic
    } else {
        n.max(8000).min(automatic)
    }
}

fn tag(content: &mut Value) {
    if let Some(text) = content.as_str() {
        *content = json!([{"type":"text","text":text}]);
    }
    if let Some(last) = content.as_array_mut().and_then(|a| a.last_mut())
        && last.is_object()
    {
        last["cache_control"] = json!({"type":"ephemeral"});
    }
}

/// Mutate only the wire copy. Conversation history must never acquire transient hints.
pub fn cache_adapter(
    provider: &str,
    model: &str,
    mode: &str,
    session: &str,
    body: &mut Value,
) -> BTreeMap<String, String> {
    let mut headers = BTreeMap::new();
    let affinity = format!("sightline-{session}");
    let style = match mode {
        "clean" | "fireworks" | "anthropic" => mode,
        _ if provider == "openrouter" && model.starts_with("anthropic/") => "anthropic",
        _ => provider,
    };
    match style {
        "fireworks" if !session.is_empty() => {
            headers.insert("x-session-affinity".into(), affinity);
        }
        "anthropic" => {
            if let Some(system) = body.get_mut("system") {
                tag(system);
            }
            if let Some(m) = body.get_mut("messages").and_then(Value::as_array_mut) {
                let n = m.len();
                if n > 0 && m[0]["role"] == "system" {
                    tag(&mut m[0]["content"]);
                }
                if n >= 2 {
                    tag(&mut m[n - 2]["content"]);
                }
            }
        }
        "openai" | "codex" if !session.is_empty() => body["prompt_cache_key"] = json!(affinity),
        _ => {}
    }
    headers
}

pub fn cached_tokens(usage: &Value, headers: &HeaderMap) -> u64 {
    for path in [
        "/prompt_tokens_details/cached_tokens",
        "/input_tokens_details/cached_tokens",
        "/prompt_cache_hit_tokens",
        "/cache_read_input_tokens",
        "/cachedContentTokenCount",
        "/usageMetadata/cachedContentTokenCount",
        "/cached_tokens",
        "/cachedInputTokens",
    ] {
        if let Some(v) = usage.pointer(path)
            && !v.is_null()
        {
            return number(v);
        }
    }
    headers
        .get("fireworks-cached-prompt-tokens")
        .and_then(|v| v.to_str().ok()?.parse().ok())
        .unwrap_or(0)
}

#[derive(Default, Clone, Debug)]
pub struct Usage {
    pub input: u64,
    pub cached: u64,
    pub output: u64,
    pub elapsed: Duration,
    pub first: Option<Duration>,
    pub last: Duration,
    pub packets: u32,
}
impl Usage {
    pub fn tps(&self) -> Option<f64> {
        let span = self.last.saturating_sub(self.first?);
        if self.packets < 2 || self.output < 8 || span < Duration::from_millis(80) {
            return None;
        }
        Some((self.output as f64 / span.as_secs_f64()).min(2500.))
    }
    pub(crate) fn merge(&mut self, u: &Value, headers: &HeaderMap) {
        let read = cached_tokens(u, headers);
        self.cached = self.cached.max(read);
        let mut input = [
            "prompt_tokens",
            "input_tokens",
            "inputTokens",
            "promptTokenCount",
        ]
        .iter()
        .map(|&k| number(&u[k]))
        .max()
        .unwrap_or(0);
        if u.get("cache_read_input_tokens").is_some()
            || u.get("cache_creation_input_tokens").is_some()
        {
            input = input
                .saturating_add(read)
                .saturating_add(number(&u["cache_creation_input_tokens"]));
        }
        self.input = self.input.max(input);
        self.output = self.output.max(
            [
                "completion_tokens",
                "output_tokens",
                "outputTokens",
                "candidatesTokenCount",
            ]
            .iter()
            .map(|&k| number(&u[k]))
            .max()
            .unwrap_or(0),
        );
    }
}

pub fn delta(previous: &str, current: &str) -> String {
    if current.is_empty() || previous.is_empty() {
        return current.into();
    }
    if previous == current {
        return UNCHANGED.into();
    }
    let mut old = previous.lines();
    let mut new = current.lines();
    let header = new.next();
    if old.next() != header {
        return current.into();
    }
    let mut seen = HashMap::<&str, usize>::new();
    for line in old {
        *seen.entry(line).or_default() += 1;
    }
    let mut omitted = 0;
    let mut changes = vec![];
    for line in new {
        if let Some(n) = seen.get_mut(line)
            && *n > 0
        {
            *n -= 1;
            omitted += 1;
        } else {
            changes.push(line);
        }
    }
    if omitted == 0 || 10 * omitted < 7 * (omitted + changes.len()) {
        return current.into();
    }
    let mut removed: Vec<_> = seen
        .into_iter()
        .filter(|(_, n)| *n > 0)
        .map(|(line, _)| line.split_whitespace().next().unwrap_or_default())
        .collect();
    removed.sort_unstable();
    let mut out = format!(
        "{}\n[Screen delta — {omitted} unchanged controls omitted]\n{}",
        header.unwrap_or_default(),
        changes.join("\n")
    );
    if !removed.is_empty() {
        out.push_str(&format!(
            "\nPrevious entries changed or removed: {}",
            removed.join(", ")
        ));
    }
    out
}

pub fn estimate(s: &str) -> u64 {
    (s.chars().count() as u64).div_ceil(4)
}
pub fn text(v: &Value) -> String {
    if let Some(s) = v.as_str() {
        return s.to_string();
    }
    v.as_array()
        .into_iter()
        .flatten()
        .filter_map(|c| c["text"].as_str())
        .collect::<Vec<_>>()
        .join("\n")
}
fn cost(content: &Value) -> u64 {
    estimate(&text(content))
        + content
            .as_array()
            .into_iter()
            .flatten()
            .filter(|p| p["type"] == "image_url")
            .count() as u64
            * 850
        + 4
}

#[derive(Default)]
pub struct History {
    pub messages: Vec<Value>,
    pub screen: String,
}
impl History {
    pub fn append(&mut self, user: Value, answer: &str) {
        self.messages.push(json!({"role":"user","content":user}));
        self.messages
            .push(json!({"role":"assistant","content":answer}));
    }
    pub fn tokens(&self, system: &str, next: &Value) -> u64 {
        estimate(system)
            + cost(next)
            + self
                .messages
                .iter()
                .map(|m| cost(&m["content"]))
                .sum::<u64>()
    }
    pub fn compact(&mut self, system: &str, next: &Value, budget: u64) -> Option<String> {
        let before = self.tokens(system, next);
        if self.messages.len() <= 10 || (before as f64) < HIGH_WATER_RATIO * budget as f64 {
            return None;
        }
        let older = self.messages.len() - 10;
        let limit = (budget / 3).min(12000) as usize;
        let mut lines = Vec::new();
        let mut room = limit;
        for msg in self.messages[..older].iter().rev() {
            if room == 0 {
                break;
            }
            let s = format!("{}: {}", msg["role"], text(&msg["content"]));
            let line: String = s.chars().take(room.min(280)).collect();
            room = room.saturating_sub(line.chars().count() + 1);
            lines.push(line);
        }
        lines.reverse();
        let summary = format!(
            "<compacted_history>\n{}\n</compacted_history>",
            lines.join("\n")
        );
        let mut compact = History::default();
        compact.append(
            json!(summary),
            "Understood. I will continue from the latest state.",
        );
        compact.messages.extend_from_slice(&self.messages[older..]);
        let after = compact.tokens(system, next);
        if after >= before {
            return None;
        }
        *self = compact;
        Some(format!("Compacted history: {before} -> {after} tok"))
    }
}
