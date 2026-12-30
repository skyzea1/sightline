//! Display strings stay separate from the identifiers saved by v2.0.9.
use super::*;
use sightline_net::providers::canonical;

pub fn title(p: &str) -> &str {
    match canonical(p) {
        "fireworks" => "Fireworks",
        "deepseek" => "DeepSeek",
        "openrouter" => "OpenRouter",
        "openai" => "OpenAI",
        "codex" => "ChatGPT (Codex)",
        "anthropic" => "Anthropic",
        "gemini" => "Google Gemini",
        "moonshot" => "Moonshot (Kimi)",
        "groq" => "Groq",
        "ollama" => "Ollama",
        "lmstudio" => "LM Studio",
        "custom" | "sightline" => "Other address",
        "assemblyai" => "AssemblyAI",
        "speechmatics" => "Speechmatics",
        "mistral" => "Mistral",
        "deepgram" => "Deepgram",
        "elevenlabs" => "ElevenLabs",
        "pc" => "This PC",
        other => other,
    }
}

pub fn key_name(provider: &str) -> String {
    format!("{}_API_KEY", canonical(provider).to_ascii_uppercase())
}

pub fn split(spec: &str) -> (&str, &str) {
    let (p, id) = spec.split_once(':').unwrap_or(("pc", spec));
    (canonical(p), id)
}

pub const MINUTES: [u64; 5] = [3, 5, 10, 30, 0];
pub const STT: &[&str] = &[
    "openrouter",
    "mistral",
    "openai",
    "groq",
    "assemblyai",
    "speechmatics",
    "deepgram",
    "pc",
];

pub fn ears<'a>(win: &'a Value, settings: &'a Settings) -> &'a str {
    if let Some(spec) = win["ears"]["model"]
        .as_str()
        .or_else(|| win["stt"].as_str())
        .filter(|s| !s.is_empty())
    {
        return spec;
    }
    let mut choices = [
        "SIGHTLINE_STT_FINAL",
        "SIGHTLINE_STT",
        "SIGHTLINE_STT_BACKUP",
    ]
    .into_iter()
    .filter_map(|key| settings.get(key))
    .filter(|v| !v.is_empty());
    choices
        .clone()
        .find(|spec| {
            let (p, _) = split(spec);
            p == "pc" || settings.get(&key_name(p)).is_some()
        })
        .or_else(|| choices.next())
        .unwrap_or("pc:moonshine-tiny")
}

pub fn transcribers(p: &str) -> &'static [(&'static str, &'static str)] {
    match canonical(p) {
        "assemblyai" => &[
            ("universal-3-6-pro", "Universal-3 Pro (Fast Sync)"),
            ("universal-2", "Universal-2"),
            ("best", "Best (Async v2)"),
        ],
        "deepgram" => &[
            ("nova-3", "Nova-3"),
            ("nova-2", "Nova-2"),
            ("whisper-large", "Whisper Large"),
        ],
        "speechmatics" => &[
            ("enhanced", "Speechmatics Enhanced"),
            ("standard", "Speechmatics Standard"),
        ],
        "openai" => &[
            ("gpt-4o-transcribe", "GPT-4o Transcribe"),
            ("gpt-4o-mini-transcribe", "GPT-4o Mini Transcribe"),
            ("whisper-1", "Whisper 1"),
        ],
        "groq" => &[
            ("whisper-large-v3-turbo", "Whisper Large V3 Turbo"),
            ("whisper-large-v3", "Whisper Large V3"),
        ],
        "mistral" => &[
            ("voxtral-mini-latest", "Voxtral Mini"),
            ("voxtral-mini-transcribe-2507", "Voxtral Mini Transcribe"),
        ],
        "openrouter" => &[
            (
                "inworld/inworld-stt-1.5-realtime",
                "Inworld STT 1.5 Realtime",
            ),
            (
                "inworld/inworld-stt-1.5-realtime:free",
                "Inworld STT 1.5 Realtime (Free)",
            ),
            ("inworld/inworld-stt-1", "Inworld STT 1"),
            (
                "mistralai/voxtral-small-transcribe-3-1",
                "Voxtral Small Transcribe 3.1",
            ),
        ],
        _ => &[("moonshine-tiny", "Moonshine Tiny")],
    }
}

pub const VOICES: &[(&str, &str, &str)] = &[
    ("system", "Built-in", "Windows · 0 RAM"),
    ("aai:aai-kyla", "Kyla", "AssemblyAI · Woman"),
    ("aai:aai-audrey", "Audrey", "AssemblyAI · Woman"),
    ("aai:aai-ernest", "Ernest", "AssemblyAI · Man"),
    ("aai:aai-carrie", "Carrie", "AssemblyAI · Woman"),
    ("aai:aai-steven", "Steven", "AssemblyAI · Man"),
    ("sm:sarah", "Sarah", "Speechmatics · British woman"),
    ("sm:theo", "Theo", "Speechmatics · British man"),
    ("sm:megan", "Megan", "Speechmatics · American woman"),
    ("sm:jack", "Jack", "Speechmatics · British man"),
    ("dg:aura-2-thalia-en", "Thalia", "Deepgram Aura-2 · Woman"),
    ("dg:aura-2-helena-en", "Helena", "Deepgram Aura-2 · Woman"),
    ("dg:aura-2-apollo-en", "Apollo", "Deepgram Aura-2 · Man"),
    ("dg:aura-2-orpheus-en", "Orpheus", "Deepgram Aura-2 · Man"),
    ("af_heart", "Heart", "American woman · Local"),
    ("af_bella", "Bella", "American woman, livelier · Local"),
    ("af_nicole", "Nicole", "American woman, soft · Local"),
    ("bf_emma", "Emma", "British woman · Local"),
    ("am_michael", "Michael", "American man · Local"),
    ("am_fenrir", "Fenrir", "American man, deeper · Local"),
    ("am_puck", "Puck", "American man, livelier · Local"),
    ("bm_george", "George", "British man · Local"),
    ("openai:alloy", "Alloy", "OpenAI"),
    ("openai:ash", "Ash", "OpenAI"),
    ("openai:ballad", "Ballad", "OpenAI"),
    ("openai:coral", "Coral", "OpenAI"),
    ("openai:echo", "Echo", "OpenAI"),
    ("openai:fable", "Fable", "OpenAI"),
    ("openai:nova", "Nova", "OpenAI"),
    ("openai:onyx", "Onyx", "OpenAI"),
    ("openai:sage", "Sage", "OpenAI"),
    ("openai:shimmer", "Shimmer", "OpenAI"),
    ("openai:verse", "Verse", "OpenAI"),
    ("openai:marin", "Marin", "OpenAI"),
    ("openai:cedar", "Cedar", "OpenAI"),
    ("groq:autumn", "Autumn", "Groq"),
    ("groq:diana", "Diana", "Groq"),
    ("groq:hannah", "Hannah", "Groq"),
    ("groq:austin", "Austin", "Groq"),
    ("groq:daniel", "Daniel", "Groq"),
    ("groq:troy", "Troy", "Groq"),
    ("elevenlabs:21m00Tcm4TlvDq8ikWAM", "Rachel", "ElevenLabs"),
];

pub fn voice_title(spec: &str) -> &str {
    VOICES
        .iter()
        .find(|v| split(v.0) == split(spec))
        .map_or(split(spec).1, |v| v.1)
}
