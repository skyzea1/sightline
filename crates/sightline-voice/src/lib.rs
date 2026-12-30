//! WASAPI input is gated locally. Only complete speech segments go to the requested service.
#![cfg(windows)]
mod cloud;
mod local;
use anyhow::{Context, Result, bail, ensure};
pub use cloud::{synthesize, transcribe, transcribers, voices};
use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
pub use local::{Models, SILERO, Vad};
use serde_json::{Value, json};
use std::{sync::mpsc, time::Duration};
use windows::{
    Win32::{
        Media::Speech::{ISpVoice, SpVoice},
        System::Com::*,
    },
    core::HSTRING,
};

fn host() -> Result<cpal::Host> {
    Ok(cpal::host_from_id(cpal::HostId::Wasapi)?)
}

pub fn record(vad: &mut Vad, timeout: Duration, stopped: impl Fn() -> bool) -> Result<Vec<f32>> {
    let device = host()?.default_input_device().context("no microphone")?;
    let supported = device.default_input_config()?;
    let config = supported.config();
    let channels = config.channels as usize;
    let hz = config.sample_rate.0;
    let (tx, rx) = mpsc::sync_channel(32);
    let error = |_: cpal::StreamError| {};
    let stream = match supported.sample_format() {
        cpal::SampleFormat::F32 => device.build_input_stream(
            &config,
            move |data: &[f32], _| {
                let _ = tx.try_send(data.to_vec());
            },
            error,
            None,
        )?,
        cpal::SampleFormat::I16 => device.build_input_stream(
            &config,
            move |data: &[i16], _| {
                let _ = tx.try_send(data.iter().map(|x| *x as f32 / 32768.).collect());
            },
            error,
            None,
        )?,
        _ => bail!("unsupported microphone format"),
    };
    stream.play()?;
    let mut frame = vec![];
    let mut utterance = vec![];
    let mut quiet = 0;
    let mut phase = 0;
    let mut voiced = 0;
    let started = std::time::Instant::now();
    while !stopped() && (timeout.is_zero() || voiced > 0 || started.elapsed() < timeout) {
        let Ok(samples) = rx.recv_timeout(Duration::from_millis(100)) else {
            continue;
        };
        for s in samples.chunks(channels) {
            phase += 16000;
            while phase >= hz {
                phase -= hz;
                frame.push(s.iter().sum::<f32>() / channels as f32);
                if frame.len() == 512 {
                    if vad.probability(&frame)? >= 0.5 {
                        quiet = 0;
                        voiced += 1;
                    } else {
                        quiet += 1;
                    }
                    if voiced > 0 {
                        utterance.extend_from_slice(&frame);
                    }
                    frame.clear();
                    if quiet >= 18 && voiced > 0 {
                        if voiced >= 3 {
                            utterance.truncate(utterance.len() - 16 * 512);
                            return Ok(utterance);
                        }
                        utterance.clear();
                        voiced = 0;
                    }
                    if utterance.len() >= 16000 * 30 {
                        return Ok(utterance);
                    }
                }
            }
        }
    }
    bail!("recording stopped or no speech detected")
}

pub fn play(samples: Vec<f32>, rate: u32) -> Result<()> {
    ensure!(!samples.is_empty() && rate > 0, "empty speech");
    let device = host()?
        .default_output_device()
        .context("no playback device")?;
    let config = device.default_output_config()?.config();
    let hz = config.sample_rate.0 as usize;
    let channels = config.channels as usize;
    let seconds = samples.len() as f64 / rate as f64;
    let mut index = 0;
    let stream = device.build_output_stream(
        &config,
        move |data: &mut [f32], _| {
            for frame in data.chunks_mut(channels) {
                let i = index * rate as usize / hz;
                frame.fill(samples.get(i).copied().unwrap_or(0.));
                index += 1;
            }
        },
        |_| {},
        None,
    )?;
    stream.play()?;
    std::thread::sleep(Duration::from_secs_f64(seconds + 0.12));
    Ok(())
}

pub fn system_speech(text: &str) -> Result<()> {
    unsafe {
        CoInitializeEx(None, COINIT_MULTITHREADED).ok()?;
        let result = (|| -> Result<()> {
            let voice: ISpVoice = CoCreateInstance(&SpVoice, None, CLSCTX_ALL)?;
            voice.Speak(&HSTRING::from(text), 16, None)?;
            Ok(())
        })();
        CoUninitialize();
        result
    }
}

#[derive(Debug, PartialEq)]
pub enum Permission {
    Allow,
    Deny,
    Redirect(String),
    Ignore,
}
pub fn permission(input: &str, question: &str, over: bool) -> Permission {
    use Permission::*;
    let normalized: String = input
        .to_lowercase()
        .chars()
        .map(|c| {
            if c.is_alphanumeric() || c == '\'' {
                c
            } else {
                ' '
            }
        })
        .collect();
    let words: Vec<_> = normalized.split_whitespace().collect();
    let clean = words.join(" ");
    if matches!(
        clean.as_str(),
        "no" | "nope"
            | "no thanks"
            | "don't"
            | "do not"
            | "deny"
            | "no don't"
            | "don't do it"
            | "don't allow it"
            | "no don't do it"
            | "stop"
            | "never mind"
            | "cancel"
    ) {
        return Deny;
    }
    let core: Vec<_> = words
        .iter()
        .copied()
        .filter(|w| {
            !matches!(
                *w,
                "please"
                    | "uh"
                    | "um"
                    | "well"
                    | "just"
                    | "now"
                    | "it"
                    | "that"
                    | "this"
                    | "thanks"
                    | "thank"
                    | "you"
                    | "so"
                    | "oh"
                    | "the"
                    | "a"
                    | "sightline"
            )
        })
        .collect();
    if core.is_empty() {
        return Ignore;
    }
    if core
        .iter()
        .all(|w| matches!(*w, "no" | "nope" | "nah" | "don't" | "dont" | "not" | "do"))
        && core.iter().any(|&w| w != "do")
    {
        return Deny;
    }
    let contrary = core.iter().any(|w| {
        matches!(
            *w,
            "no" | "nope"
                | "nah"
                | "don't"
                | "dont"
                | "not"
                | "never"
                | "stop"
                | "cancel"
                | "without"
                | "instead"
                | "but"
                | "wait"
                | "skip"
                | "leave"
                | "rather"
        )
    });
    let label = question
        .lines()
        .next()
        .unwrap_or_default()
        .split('"')
        .nth(1)
        .unwrap_or_default()
        .to_lowercase();
    let known = |s: &str| label.split_whitespace().any(|x| x == s);
    let sure = |s: &str| {
        matches!(
            s,
            "yes" | "yeah" | "yep" | "yup" | "sure" | "ok" | "okay" | "allow" | "confirm"
        )
    };
    if !contrary && (!over || matches!(words[0], "yes" | "yeah" | "yep")) {
        if core == ["go", "ahead"]
            || sure(core[0])
                && core[1..].iter().all(|w| {
                    known(w) || sure(w) || matches!(*w, "go" | "ahead" | "do" | "click" | "press")
                })
        {
            return Allow;
        }
        if !over
            && core.iter().any(|w| known(w))
            && core
                .iter()
                .all(|w| known(w) || matches!(*w, "click" | "press"))
        {
            return Allow;
        }
    }
    if !matches!(core[0], "keep" | "continue" | "carry" | "next" | "skip")
        && (words.len() < 2 || over && !contrary)
    {
        return Ignore;
    }
    Redirect(input.trim().into())
}

fn natural(s: &str) -> String {
    let mut text = s
        .replace("https://", "")
        .replace("http://", "")
        .replace('&', " and ")
        .replace('%', " percent ")
        .replace('@', " at ");
    let price = regex::Regex::new(r"\$(\d+)(?:\.(\d\d))?").unwrap();
    text = price
        .replace_all(&text, |v: &regex::Captures| {
            format!(
                "{} dollars{}",
                &v[1],
                v.get(2)
                    .map_or(String::new(), |s| format!(" and {} cents", s.as_str()))
            )
        })
        .into_owned();
    text.replace(':', " ")
}

#[test]
fn permission_examples() {
    use Permission::*;
    let reset = "Sightline wants to click \"Reset\"\nin \"Typing Test - Brave\"";
    for s in [
        "Yes.",
        "Yeah",
        "Okay.",
        "Go ahead.",
        "Yes, reset it.",
        "Yes please go ahead",
        "Click reset.",
        "Sure, do it.",
    ] {
        assert_eq!(permission(s, reset, false), Allow, "{s}");
    }
    for s in [
        "No.",
        "Don't",
        "No, no, no.",
        "No, please don't.",
        "Stop.",
        "Never mind",
        "do not do that",
    ] {
        assert_eq!(permission(s, reset, false), Deny, "{s}");
    }
    for s in [
        "Don't reset, continue.",
        "No, continue with the second paragraph.",
        "Continue.",
        "Okay, continue the typing.",
        "Yes but don't reset",
        "Just keep typing",
        "Don't reset.",
        "Okay, don't click it.",
        "Yes, continue.",
        "type the next paragraph instead",
        "Okay wait",
        "okay typing test",
    ] {
        assert_eq!(permission(s, reset, false), Redirect(s.into()), "{s}");
    }
    for s in ["Scrawny.", "um", "please", ""] {
        assert_eq!(permission(s, reset, false), Ignore);
    }
    let send = "Sightline wants to click \"Send\"\nin \"Mail\"";
    for s in [
        "Click send.",
        "Allow it?",
        "Okay",
        "wants to click send",
        "the weather is nice today",
    ] {
        assert_eq!(permission(s, send, true), Ignore);
    }
    assert_eq!(permission("Yes, send it", send, true), Allow);
    assert_eq!(
        permission("Don't send, continue", send, true),
        Redirect("Don't send, continue".into())
    );
    assert_eq!(permission("No", send, true), Deny);
}
