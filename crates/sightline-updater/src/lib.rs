//! Downloads are staged on the destination volume and verified before launching.
#![cfg(windows)]
use anyhow::{Context, Result, ensure};
use reqwest::blocking::Client;
use serde_json::Value;
use sha2::{Digest, Sha256};
use sightline_types::{VERSION, is_valid_version};
use std::{
    io::{Read, Write},
    os::windows::process::CommandExt,
    path::{Path, PathBuf},
    process::Command,
    time::Duration,
};

const API: &str = "https://api.github.com/repos/skyzea1/sightline/releases/latest";
const PREFIX: &str = "https://github.com/skyzea1/sightline/releases/download/";
pub const FLAGS: [&str; 3] = ["/SILENT", "/CLOSEAPPLICATIONS", "/FORCECLOSEAPPLICATIONS"];
const PORTABLE: &str = r#"
$ErrorActionPreference='Stop'
$parent=Get-Process -Id $env:SIGHTLINE_PID -ErrorAction SilentlyContinue
if ($parent) { Wait-Process -InputObject $parent -Timeout 60 }
$src=$env:SIGHTLINE_NEW
$dst=$env:SIGHTLINE_DEST
if ((Get-FileHash -LiteralPath $src -Algorithm SHA256).Hash -ne $env:SIGHTLINE_HASH) { exit 1 }
Move-Item -LiteralPath $src -Destination $dst -Force
Start-Process -FilePath $dst
"#;

fn version_key(v: &str) -> (usize, &str) {
    (v.len(), v)
}
pub fn installed(path: &Path) -> bool {
    path.with_file_name("unins000.exe").is_file()
}

fn asset(data: &Value, tag: &str, name: &str) -> Result<String> {
    let expected = format!("{PREFIX}{tag}/{name}");
    ensure!(
        is_valid_version(tag)
            && data["assets"].as_array().is_some_and(|a| a
                .iter()
                .any(|row| row["name"] == name && row["browser_download_url"] == expected)),
        "missing or invalid release asset"
    );
    Ok(expected)
}
fn checksum(sums: &str, name: &str) -> Result<String> {
    let hashes: Vec<_> = sums
        .lines()
        .filter_map(|line| {
            let mut words = line.split_whitespace();
            let hash = words.next()?;
            (words.next()?.trim_start_matches('*') == name
                && words.next().is_none()
                && hash.len() == 64
                && hash.bytes().all(|c| c.is_ascii_hexdigit()))
            .then(|| hash.to_lowercase())
        })
        .collect();
    ensure!(hashes.len() == 1, "missing or ambiguous checksum");
    Ok(hashes[0].clone())
}
fn client() -> Result<Client> {
    Ok(Client::builder()
        .user_agent(concat!("Sightline/", env!("CARGO_PKG_VERSION")))
        .https_only(true)
        .redirect(reqwest::redirect::Policy::custom(|attempt| {
            if attempt.previous().len() < 4
                && matches!(
                    attempt.url().host_str(),
                    Some(
                        "github.com"
                            | "release-assets.githubusercontent.com"
                            | "objects.githubusercontent.com"
                    )
                )
            {
                attempt.follow()
            } else {
                attempt.stop()
            }
        }))
        .timeout(Duration::from_secs(150))
        .build()?)
}

pub struct Update {
    pub tag: String,
    setup: bool,
    path: PathBuf,
    url: String,
    hash: String,
}
pub fn check() -> Result<Option<Update>> {
    let http = client()?;
    let data: Value = http.get(API).send()?.error_for_status()?.json()?;
    let tag = data["tag_name"].as_str().context("missing tag")?;
    ensure!(is_valid_version(tag), "invalid version");
    if version_key(tag) <= version_key(VERSION) {
        return Ok(None);
    }
    let path = std::env::current_exe()?;
    let setup = installed(&path);
    let name = format!(
        "Sightline-{tag}-{}.exe",
        if setup { "Setup" } else { "Portable" }
    );
    let url = asset(&data, tag, &name)?;
    let sums = http
        .get(asset(&data, tag, "SHA256SUMS.txt")?)
        .send()?
        .error_for_status()?
        .text()?;
    Ok(Some(Update {
        tag: tag.into(),
        setup,
        path,
        url,
        hash: checksum(&sums, &name)?,
    }))
}

fn verify(
    mut source: impl Read,
    mut dest: impl Write,
    len: u64,
    hash: &str,
    mut progress: impl FnMut(f32),
) -> Result<()> {
    let mut digest = Sha256::new();
    let mut total = 0;
    let mut buf = [0; 65536];
    loop {
        let n = source.read(&mut buf)?;
        if n == 0 {
            break;
        }
        total += n as u64;
        ensure!(total <= 256 * 1024 * 1024, "update too large");
        digest.update(&buf[..n]);
        dest.write_all(&buf[..n])?;
        if len != 0 {
            progress((total as f32 / len as f32).min(0.99));
        }
    }
    ensure!(
        total > 0 && (len == 0 || total == len) && format!("{:x}", digest.finalize()) == hash,
        "checksum mismatch"
    );
    progress(1.);
    Ok(())
}

impl Update {
    /// The caller must close the application once the child starts.
    pub fn apply(self, progress: impl FnMut(f32)) -> Result<()> {
        let response = client()?.get(&self.url).send()?.error_for_status()?;
        let len = response.content_length().unwrap_or(0);
        let dir = if self.setup {
            std::env::temp_dir()
        } else {
            self.path
                .parent()
                .context("missing executable directory")?
                .into()
        };
        let mut file = tempfile::Builder::new()
            .prefix("Sightline-")
            .suffix(if self.setup { "-Setup.exe" } else { ".new" })
            .tempfile_in(dir)?;
        verify(response, &mut file, len, &self.hash, progress)?;
        file.as_file().sync_all()?;
        let staged = file.into_temp_path().keep()?;
        if self.setup {
            Command::new(staged).args(FLAGS).spawn()?;
        } else {
            let powershell =
                PathBuf::from(std::env::var_os("SystemRoot").context("missing Windows directory")?)
                    .join(r"System32\WindowsPowerShell\v1.0\powershell.exe");
            Command::new(powershell)
                .creation_flags(0x08000000)
                .env("SIGHTLINE_NEW", staged)
                .env("SIGHTLINE_DEST", self.path)
                .env("SIGHTLINE_HASH", self.hash)
                .env("SIGHTLINE_PID", std::process::id().to_string())
                .args([
                    "-NoProfile",
                    "-NonInteractive",
                    "-WindowStyle",
                    "Hidden",
                    "-Command",
                    PORTABLE,
                ])
                .spawn()?;
        }
        Ok(())
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn exact_release_path() {
        let data = serde_json::json!({"assets":[{"name":"a.exe","browser_download_url":format!("{PREFIX}v3.1.0/a.exe")}]});
        assert!(asset(&data, "v3.1.0", "a.exe").is_ok());
        assert!(asset(&data, "v3.0.0", "a.exe").is_err());
        assert!(asset(&data, "v3.1.0", "../a.exe").is_err());
        assert!(version_key("v10.0.0") > version_key("v9.9.9"));
    }
    #[test]
    fn checksum_gate() -> Result<()> {
        let bytes = b"MZ-test";
        let hash = format!("{:x}", Sha256::digest(bytes));
        assert_eq!(checksum(&format!("{hash}  a.exe"), "a.exe")?, hash);
        assert!(checksum("", "a.exe").is_err());
        assert!(verify(&bytes[..], vec![], 7, "bad", |_| {}).is_err());
        let mut f = 0.;
        verify(&bytes[..], vec![], 7, &hash, |x| f = x)?;
        assert_eq!(f, 1.);
        Ok(())
    }
    #[test]
    fn install_detection() -> Result<()> {
        let dir = tempfile::tempdir()?;
        let p = dir.path().join("Sightline.exe");
        assert!(!installed(&p));
        std::fs::write(p.with_file_name("unins000.exe"), [])?;
        assert!(installed(&p));
        assert_eq!(FLAGS[0], "/SILENT");
        assert!(
            PORTABLE.contains("Wait-Process")
                && PORTABLE.contains("Move-Item")
                && PORTABLE.contains("Start-Process")
        );
        Ok(())
    }
}
