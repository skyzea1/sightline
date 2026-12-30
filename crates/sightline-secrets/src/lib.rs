//! Per-user storage. No unencrypted fallback for writes.
#![cfg(windows)]
mod dpapi;
pub use dpapi::{protect, unprotect};

use anyhow::{Context, Result, ensure};
use regex::Regex;
use serde_json::Value;
use std::{
    collections::BTreeMap,
    fs,
    io::{ErrorKind, Write},
    path::{Path, PathBuf},
    sync::LazyLock,
};
use tempfile::NamedTempFile;

type Map = BTreeMap<String, String>;
pub fn is_secret_key(key: &str) -> bool {
    let name = key.trim().to_ascii_uppercase();
    ["_API_KEY", "_SECRET", "_TOKEN", "_AUTH_KEY"]
        .iter()
        .any(|suffix| name.ends_with(suffix))
        || name.starts_with("CUSTOM_PROVIDER_KEY_")
}

pub fn atomic_write(file: &Path, bytes: &[u8]) -> Result<()> {
    let dir = file.parent().context("no parent directory")?;
    fs::create_dir_all(dir)?;
    let mut tmp = NamedTempFile::new_in(dir)?;
    tmp.write_all(bytes)?;
    tmp.as_file().sync_all()?;
    tmp.persist(file)?;
    Ok(())
}

fn optional(path: &Path) -> Result<String> {
    match fs::read_to_string(path) {
        Err(e) if e.kind() == ErrorKind::NotFound => Ok(String::new()),
        v => Ok(v?.trim_start_matches('\u{feff}').to_owned()),
    }
}

fn copy_tree(src: &Path, dst: &Path) -> Result<()> {
    let meta = fs::symlink_metadata(src)?;
    use std::os::windows::fs::MetadataExt;
    ensure!(
        meta.file_attributes() & 0x400 == 0,
        "cannot migrate a reparse point"
    );
    if meta.is_dir() {
        fs::create_dir_all(dst)?;
        for entry in fs::read_dir(src)? {
            let entry = entry?;
            copy_tree(&entry.path(), &dst.join(entry.file_name()))?;
        }
    } else {
        fs::copy(src, dst)?;
    }
    Ok(())
}

pub fn data_dir() -> Result<PathBuf> {
    let local =
        PathBuf::from(std::env::var_os("LOCALAPPDATA").context("LOCALAPPDATA unavailable")?);
    Ok(local.join("Sightline"))
}

fn first_run(root: &Path) -> Result<()> {
    if root.try_exists()? {
        return Ok(());
    }
    let parent = root.parent().context("missing profile")?;
    let old = parent.join("ZeroDive");
    if !old.try_exists()? {
        fs::create_dir_all(root)?;
        return Ok(());
    }
    let staged = tempfile::tempdir_in(parent)?;
    for name in [
        ".env",
        "secrets.dpapi",
        "window.json",
        ".sightline.json",
        "instructions.txt",
        "settings.json",
        "custom_prompt.txt",
        "custom_instructions.txt",
        "system_prompt_override.txt",
        "system_override.txt",
        "chats",
        "models",
    ] {
        let src = old.join(name);
        if src.try_exists()? {
            copy_tree(&src, &staged.path().join(name))?
        }
    }
    fs::rename(staged.path(), root)?;
    Ok(())
}

fn pair(line: &str) -> Option<(&str, &str)> {
    let (name, value) = line.trim().split_once('=')?;
    if name.starts_with('#') {
        return None;
    }
    Some((name.trim(), value.trim().trim_matches(['\'', '"'])))
}

fn current(key: &str) -> String {
    key.strip_prefix("ZERODIVE_")
        .map_or_else(|| key.to_owned(), |suffix| format!("SIGHTLINE_{suffix}"))
}

pub struct Settings {
    root: PathBuf,
    prefs: Map,
    secrets: Map,
    encrypted: Map,
}

impl Settings {
    pub fn open(root: &Path) -> Result<Self> {
        first_run(root)?;
        let env = root.join(".env");
        let vault = root.join("secrets.dpapi");
        let mut encrypted: Map = if vault.try_exists()? {
            serde_json::from_str(&optional(&vault)?)?
        } else {
            Map::new()
        };
        let mut secrets = Map::new();
        let mut prefs = Map::new();
        let mut dirty = false;
        for (key, token) in &mut encrypted {
            let (value, legacy) = dpapi::decode(token)?;
            if legacy {
                *token = protect(&value)?;
                dirty = true;
            }
            secrets.insert(current(key), value);
        }
        let plaintext = std::env::var("SIGHTLINE_ENV_PLAINTEXT").as_deref() == Ok("1");
        let mut kept = Vec::new();
        let mut strip = false;
        for line in optional(&env)?.lines() {
            let Some((name, value)) = pair(line) else {
                kept.push(line.to_string());
                continue;
            };
            let key = current(name);
            if is_secret_key(&key) && !value.is_empty() {
                if !plaintext {
                    encrypted.insert(key.clone(), protect(value)?);
                    strip = true;
                }
                secrets.insert(key, value.to_string());
                if plaintext {
                    kept.push(line.to_string());
                }
                continue;
            }
            let mut value = value.to_string();
            let mut changed = false;
            if key == "SIGHTLINE_CUSTOM_PROVIDERS" && !value.is_empty() {
                let mut list: Vec<Value> = serde_json::from_str(&value)?;
                for (i, item) in list.iter_mut().enumerate() {
                    let Some(api) = item.get("api_key").and_then(Value::as_str).map(str::trim)
                    else {
                        continue;
                    };
                    if api.is_empty() || api.starts_with("vault:") {
                        continue;
                    }
                    let mut id = format!("CUSTOM_PROVIDER_KEY_{i}");
                    while secrets.get(&id).is_some_and(|v| v != api) {
                        id.push('_');
                    }
                    secrets.insert(id.clone(), api.to_owned());
                    if !plaintext {
                        encrypted.insert(id.clone(), protect(api)?);
                    }
                    item["api_key"] = Value::String(format!("vault:{id}"));
                    changed = true;
                }
                if changed {
                    value = serde_json::to_string(&list)?;
                }
            }
            if changed && !plaintext {
                kept.push(format!("{name}={value}"));
                strip = true;
            } else {
                kept.push(line.to_string());
            }
            if name == key {
                prefs.insert(key, value);
            } else {
                prefs.entry(key).or_insert(value);
            }
        }
        if dirty || strip {
            atomic_write(&vault, &serde_json::to_vec_pretty(&encrypted)?)?;
        }
        if strip {
            write_lines(&env, &kept)?;
        }
        Ok(Self {
            root: root.to_owned(),
            prefs,
            secrets,
            encrypted,
        })
    }

    pub fn get(&self, key: &str) -> Option<&str> {
        self.secrets
            .get(key)
            .or_else(|| self.prefs.get(key))
            .map(String::as_str)
    }

    pub fn save(&mut self, key: &str, value: Option<&str>) -> Result<()> {
        ensure!(
            !key.is_empty() && key.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_'),
            "invalid setting"
        );
        let value = value.map(str::trim);
        ensure!(
            value.is_none_or(|v| !v.is_empty() && !v.contains(['\n', '\r'])),
            "invalid value"
        );
        let env = self.root.join(".env");
        let mut lines: Vec<_> = optional(&env)?
            .lines()
            .filter(|l| pair(l).is_none_or(|(k, _)| current(k) != key))
            .map(str::to_owned)
            .collect();
        if is_secret_key(key) {
            let mut next = self.encrypted.clone();
            next.retain(|k, _| current(k) != key);
            if let Some(v) = value {
                ensure!(!v.contains(char::is_whitespace), "invalid API key");
                next.insert(key.into(), protect(v)?);
            }
            atomic_write(
                &self.root.join("secrets.dpapi"),
                &serde_json::to_vec_pretty(&next)?,
            )?;
            self.encrypted = next;
            self.secrets.remove(key);
            if let Some(v) = value {
                self.secrets.insert(key.into(), v.into());
            }
        } else if let Some(v) = value {
            if key == "SIGHTLINE_CUSTOM_PROVIDERS" {
                let items: Vec<Value> = serde_json::from_str(v)?;
                ensure!(
                    items.iter().all(|item| item
                        .get("api_key")
                        .and_then(Value::as_str)
                        .is_none_or(|k| k.is_empty() || k.starts_with("vault:"))),
                    "store custom secrets in the vault first"
                );
            }
            lines.push(format!("{key}={v}"));
        }
        write_lines(&env, &lines)?;
        if !is_secret_key(key) {
            self.prefs.remove(key);
            if let Some(v) = value {
                self.prefs.insert(key.into(), v.into());
            }
        }
        Ok(())
    }

    pub fn redact(&self, s: &str) -> String {
        redact(s, self.secrets.values().map(String::as_str))
    }
    pub fn scrub(&self, v: &mut Value) {
        match v {
            Value::String(s) => *s = self.redact(s),
            Value::Array(items) => items.iter_mut().for_each(|item| self.scrub(item)),
            Value::Object(map) => {
                for (k, item) in map {
                    if is_secret_key(k)
                        || matches!(
                            k.to_ascii_lowercase().as_str(),
                            "api_key" | "secret" | "token" | "authorization" | "x-api-key"
                        )
                    {
                        *item = Value::String("[REDACTED]".into());
                    } else {
                        self.scrub(item)
                    }
                }
            }
            _ => {}
        }
    }
}

fn write_lines(path: &Path, lines: &[String]) -> Result<()> {
    let mut bytes = lines.join("\n");
    if !lines.is_empty() {
        bytes.push('\n');
    }
    atomic_write(path, bytes.as_bytes())
}

pub fn redact<'a>(s: &str, values: impl IntoIterator<Item = &'a str>) -> String {
    static KEYS: LazyLock<Regex> =
        LazyLock::new(|| Regex::new(r"\b(?:(?:sk-|fw_|gsk_)[\w-]{12,}|AIza[\w-]{20,})").unwrap());
    static PAIRS: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(r#"(?i)(Bearer\s+|(?:x-api-key|api[_-]?key|authorization|token|secret)["']?\s*[:=]\s*["']?(?:Bearer\s+)?)[a-z0-9._~+/=-]+"#).unwrap()
    });
    let mut values: Vec<_> = values.into_iter().filter(|v| !v.is_empty()).collect();
    values.sort_by_key(|v| std::cmp::Reverse(v.len()));
    let mut out = s.to_string();
    for v in values {
        out = out.replace(v, "[REDACTED]");
    }
    PAIRS
        .replace_all(&KEYS.replace_all(&out, "[REDACTED]"), "$1[REDACTED]")
        .into_owned()
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn migration_and_editing() -> Result<()> {
        let dir = tempfile::tempdir()?;
        let old = dir.path().join("ZeroDive");
        fs::create_dir_all(old.join("chats"))?;
        fs::write(old.join("chats/a.json"), "{}")?;
        fs::write(
            old.join(".env"),
            "# note\nZERODIVE_VISION=always\nGROQ_API_KEY=old\nSIGHTLINE_CUSTOM_PROVIDERS=[{\"api_key\":\"hidden\"}]\n",
        )?;
        let root = dir.path().join("Sightline");
        let mut s = Settings::open(&root)?;
        assert!(root.join("chats/a.json").exists());
        assert_eq!(s.get("SIGHTLINE_VISION"), Some("always"));
        assert_eq!(s.get("CUSTOM_PROVIDER_KEY_0"), Some("hidden"));
        for file in [".env", "secrets.dpapi"] {
            let text = optional(&root.join(file))?;
            assert!(!text.contains("hidden"));
        }
        assert!(optional(&root.join(".env"))?.contains("vault:CUSTOM_PROVIDER_KEY_0"));
        s.save("GROQ_API_KEY", Some(" new \n"))?;
        assert_eq!(Settings::open(&root)?.get("GROQ_API_KEY"), Some("new"));
        for bad in ["", "two words", "x\nB=c"] {
            assert!(s.save("GROQ_API_KEY", Some(bad)).is_err());
        }
        s.save("GROQ_API_KEY", None)?;
        assert!(Settings::open(&root)?.get("GROQ_API_KEY").is_none());
        assert!(optional(&root.join(".env"))?.starts_with("# note\n"));
        Ok(())
    }

    #[test]
    fn corrupt_vault_preserves_files() -> Result<()> {
        let dir = tempfile::tempdir()?;
        let env = dir.path().join(".env");
        fs::write(&env, "GROQ_API_KEY=secret")?;
        fs::write(dir.path().join("secrets.dpapi"), "{")?;
        assert!(Settings::open(dir.path()).is_err());
        assert_eq!(optional(&env)?, "GROQ_API_KEY=secret");
        Ok(())
    }

    #[test]
    fn redact_logs() {
        for v in [
            "sk-proj-abcdefghijklmn",
            "fw_abcdefghijklmn",
            "gsk_abcdefghijklmn",
            "AIza12345678901234567890",
            "Bearer abcdefghijklmn",
            "x-api-key: abcdefghijklmn",
            "secret=abc",
            "authorization: Bearer abcdefghijklmn",
            "opaque",
        ] {
            let out = redact(v, ["opaque"]);
            assert!(out.contains("[REDACTED]") && !out.contains("abc"));
        }
        assert!(is_secret_key("test_auth_key"));
        assert!(!is_secret_key("SIGHTLINE_USE_SYSTEM_KEYS"));
    }
}
