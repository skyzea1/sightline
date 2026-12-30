use anyhow::{Result, ensure};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use sightline_net::Usage;
use sightline_secrets::{Settings, atomic_write};
use std::path::Path;

#[derive(Default, Clone, Debug, Serialize, Deserialize)]
#[serde(default)]
pub struct Turn {
    pub task: String,
    pub status: String,
    pub answer: String,
    pub did: Vec<String>,
    #[serde(flatten)]
    pub extra: Map<String, Value>,
}
#[derive(Default, Clone, Debug, Serialize, Deserialize)]
#[serde(default)]
pub struct Stats {
    pub turns: u64,
    pub steps: u64,
    pub llm_ms: f64,
    pub ttft_sum: f64,
    pub ttft_n: u64,
    pub tokens_in: u64,
    pub tokens_cached: u64,
    pub tokens_out: u64,
    pub last_in: u64,
    pub sys_tok: u64,
    pub screen_tok: u64,
    pub chat_tok: u64,
    pub ctx_max: u64,
    #[serde(rename = "gen_tok", alias = "generated")]
    pub generated: u64,
    #[serde(rename = "gen_ms", alias = "generation_ms")]
    pub generation_ms: f64,
    #[serde(flatten)]
    pub extra: Map<String, Value>,
}
impl Stats {
    pub fn add(&mut self, u: &Usage) {
        self.llm_ms += u.elapsed.as_secs_f64() * 1000.;
        self.tokens_in += u.input;
        self.tokens_out += u.output;
        self.tokens_cached += u.cached;
        self.last_in = u.input;
        if let Some(t) = u.first {
            self.ttft_sum += t.as_secs_f64() * 1000.;
            self.ttft_n += 1;
            if let Some(rate) = u.tps() {
                self.generated += u.output;
                self.generation_ms += u.output as f64 * 1000. / rate;
            }
        }
    }
    pub fn tps(&self) -> f64 {
        1000. * self.generated as f64 / self.generation_ms.max(1.)
    }
}

#[derive(Default, Clone, Debug, Serialize, Deserialize)]
#[serde(default)]
pub struct Chat {
    pub id: String,
    pub title: String,
    pub updated: String,
    pub ts: f64,
    pub said: Vec<(String, String)>,
    pub turns: Vec<Turn>,
    pub stats: Stats,
    #[serde(flatten)]
    pub extra: Map<String, Value>,
}
impl Chat {
    pub fn load(path: &Path) -> Result<Self> {
        Ok(serde_json::from_slice(&std::fs::read(path)?)?)
    }
    pub fn save(&mut self, root: &Path, s: &Settings) -> Result<()> {
        let Some((_, first)) = self
            .said
            .iter()
            .find(|(k, t)| k == "you" && !t.trim().is_empty())
        else {
            return Ok(());
        };
        let now = chrono::Local::now();
        let dir = root.join("chats");
        if self.id.is_empty() {
            let mut date = now;
            loop {
                self.id = date.format("%Y%m%d-%H%M%S").to_string();
                if !dir.join(format!("{}.json", self.id)).try_exists()? {
                    break;
                }
                date += chrono::Duration::seconds(1);
            }
        }
        ensure!(
            self.id
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_'),
            "invalid chat id"
        );
        self.title = first
            .split_whitespace()
            .collect::<Vec<_>>()
            .join(" ")
            .chars()
            .take(72)
            .collect();
        self.updated = now.format("%Y-%m-%d %H:%M").to_string();
        self.ts = now.timestamp_millis() as f64 / 1000.;
        let mut value = serde_json::to_value(&*self)?;
        for (key, max) in [("said", 400), ("turns", 60)] {
            if let Some(items) = value[key].as_array_mut() {
                items.drain(..items.len().saturating_sub(max));
            }
        }
        s.scrub(&mut value);
        atomic_write(
            &dir.join(format!("{}.json", self.id)),
            &serde_json::to_vec_pretty(&value)?,
        )
    }
}

pub fn remember(turns: &[Turn]) -> String {
    let (mut detailed, mut brief) = (240000usize, 120000usize);
    let mut kept = vec![];
    for (i, t) in turns.iter().enumerate().rev() {
        let short = format!(
            "{}. User: {:.6000}\n   Result ({}): {:.3000}",
            i + 1,
            t.task,
            t.status,
            t.answer
        );
        let steps = t
            .did
            .iter()
            .map(|s| {
                s.lines()
                    .next()
                    .unwrap_or_default()
                    .chars()
                    .take(300)
                    .collect::<String>()
            })
            .collect::<Vec<_>>()
            .join("; ");
        let full = if steps.is_empty() {
            short.clone()
        } else {
            format!("{short}\n   Steps: {steps}")
        };
        if full.len() <= detailed {
            detailed -= full.len();
            kept.push(full);
        } else if short.len() <= brief {
            detailed = 0;
            brief -= short.len();
            kept.push(short);
        } else {
            kept.push(format!("(turns 1 to {} are too old to show)", i + 1));
            break;
        }
    }
    kept.reverse();
    format!("Earlier in this chat (oldest first):\n{}", kept.join("\n"))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn ordered_append_only_memory() {
        let turns: Vec<_> = (0..200)
            .map(|i| Turn {
                task: format!("task {i} {}", "x".repeat(300)),
                did: (0..40).map(|n| format!("step {i}.{n}")).collect(),
                ..Default::default()
            })
            .collect();
        let s = remember(&turns);
        assert!(s.starts_with(&remember(&turns[..100])));
        for i in 0..200 {
            assert!(s.contains(&format!("step {i}.39")));
        }
    }
    #[test]
    fn bounded_memory() {
        let turns: Vec<_> = (0..2000)
            .map(|i| Turn {
                task: format!("task {i} {}", "x".repeat(300)),
                answer: "y".repeat(300),
                did: vec!["z".repeat(100); 10],
                ..Default::default()
            })
            .collect();
        let s = remember(&turns);
        assert!(s.len() < 365000 && s.contains("task 1999") && !s.contains("task 0 "));
    }
    #[test]
    fn redacted_legacy_roundtrip() -> Result<()> {
        let d = tempfile::tempdir()?;
        let mut settings = Settings::open(d.path())?;
        settings.save("GROQ_API_KEY", Some("topsecret123"))?;
        let mut chat: Chat = serde_json::from_str(
            r#"{"id":"20260101-121200","said":[["you","hello topsecret123"]],"turns":[{"status":"done","did":["type -> ok"]}],"stats":{"steps":1,"legacy":42,"gen_tok":12,"gen_ms":500.0}}"#,
        )?;
        chat.save(d.path(), &settings)?;
        let loaded = Chat::load(&d.path().join("chats/20260101-121200.json"))?;
        assert_eq!(loaded.said[0].1, "hello [REDACTED]");
        assert_eq!(loaded.stats.tps(), 24.);
        assert_eq!(loaded.stats.extra["legacy"], 42);
        assert!(remember(&loaded.turns).contains("Steps: type -> ok"));
        Ok(())
    }
}
