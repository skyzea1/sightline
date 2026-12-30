use super::*;
use base64::{Engine, engine::general_purpose::STANDARD};
use reqwest::blocking::{
    Client,
    multipart::{Form, Part},
};
use std::io::Cursor;

fn client() -> Result<Client> {
    Ok(Client::builder()
        .redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_secs(45))
        .build()?)
}
fn pcm(samples: &[f32]) -> impl Iterator<Item = i16> + '_ {
    samples.iter().map(|v| (v.clamp(-1., 1.) * 32767.) as i16)
}
fn wav(samples: &[f32]) -> Result<Vec<u8>> {
    let mut bytes = Cursor::new(vec![]);
    let mut writer = hound::WavWriter::new(
        &mut bytes,
        hound::WavSpec {
            channels: 1,
            sample_rate: 16000,
            bits_per_sample: 16,
            sample_format: hound::SampleFormat::Int,
        },
    )?;
    for s in pcm(samples) {
        writer.write_sample(s)?;
    }
    writer.finalize()?;
    Ok(bytes.into_inner())
}

fn openrouter(model: &str, key: &str, samples: &[f32]) -> Result<String> {
    use tungstenite::{Message, client::IntoClientRequest, connect};
    let mut url = reqwest::Url::parse("wss://openrouter.ai/api/alpha/realtime")?;
    url.query_pairs_mut().append_pair("model", model);
    let mut request = url.as_str().into_client_request()?;
    request
        .headers_mut()
        .insert("Authorization", format!("Bearer {key}").parse()?);
    let (mut ws, _) = connect(request)?;
    ws.send(Message::text(json!({"audioProtocol":"BINARY","transcribeConfig":{"audioEncoding":"LINEAR16","sampleRateHertz":16000,"numberOfChannels":1,"language":"en","inworldSttV1Config":{"vadThreshold":0}}}).to_string()))?;
    for block in samples.chunks(2048) {
        ws.send(Message::binary(
            pcm(block).flat_map(i16::to_le_bytes).collect::<Vec<_>>(),
        ))?;
    }
    ws.send(Message::text(r#"{"endTurn":{}}"#))?;
    loop {
        let message = ws.read()?;
        if message.is_text() {
            let data: Value = serde_json::from_str(message.to_text()?)?;
            let transcript = &data["result"]["transcription"];
            if transcript["isFinal"] == true {
                return Ok(transcript["transcript"]
                    .as_str()
                    .context("empty transcript")?
                    .into());
            }
            ensure!(data["error"].is_null(), "speech service error");
        }
    }
}

pub fn transcribers(provider: &str, key: &str) -> Result<Vec<(String, String)>> {
    let url = match provider {
        "openrouter" => "https://openrouter.ai/api/v1/models?output_modalities=transcription",
        "groq" => "https://api.groq.com/openai/v1/models",
        "openai" => "https://api.openai.com/v1/models",
        "mistral" => "https://api.mistral.ai/v1/models",
        _ => bail!("unknown speech provider"),
    };
    let rows: Value = client()?.get(url).bearer_auth(key).timeout(Duration::from_secs(15)).send()?.error_for_status()?.json()?;
    Ok(rows["data"].as_array().context("missing speech models")?.iter().filter_map(|row| {
        let id = row["id"].as_str()?;
        if provider == "openrouter" {
            if !row["architecture"]["output_modalities"].as_array()?.iter().any(|m| m == "transcription")
                || id.contains("realtime") && !id.starts_with("inworld/") {
                return None;
            }
        } else if !(id.contains("transcribe") || id.contains("whisper")) || id.contains("realtime") || id.contains("diarize") {
            return None;
        }
        let name = row["name"].as_str().unwrap_or(id);
        Some((id.into(), name.split_once(": ").map_or(name, |(_, n)| n).into()))
    }).collect())
}

pub fn voices(provider: &str, key: &str) -> Result<Vec<(String, String, String)>> {
    let http = client()?;
    let (req, list, field, prefix, label) = match provider {
        "elevenlabs" => (http.get("https://api.elevenlabs.io/v1/voices").header("xi-api-key", key), "voices", "voice_id", "elevenlabs", "ElevenLabs"),
        "deepgram" => (http.get("https://api.deepgram.com/v1/models").header("Authorization", format!("Token {key}")), "tts", "canonical_name", "dg", "Deepgram Aura-2"),
        _ => bail!("unknown voice provider"),
    };
    let rows: Value = req.timeout(Duration::from_secs(15)).send()?.error_for_status()?.json()?;
    Ok(rows[list].as_array().context("missing voices")?.iter().filter_map(|row| {
        let id = row[field].as_str()?;
        if prefix == "dg" && !id.starts_with("aura-2-") {
            return None;
        }
        let name = row["name"].as_str().unwrap_or(id);
        Some((format!("{prefix}:{id}"), name.into(), label.into()))
    }).collect())
}

fn assembly(http: &Client, model: &str, key: &str, bytes: Vec<u8>) -> Result<String> {
    if model != "best" {
        let file = Part::bytes(bytes.clone()).file_name("speech.wav").mime_str("audio/wav")?;
        let res = http.post("https://sync.assemblyai.com/transcribe")
            .header("authorization", key).header("X-AAI-Model", model)
            .multipart(Form::new().part("file", file)).send()?;
        if res.status().is_success() || matches!(res.status().as_u16(), 401 | 403) {
            let data: Value = res.error_for_status()?.json()?;
            return Ok(data["text"].as_str().context("missing transcript")?.trim().into());
        }
    }
    let upload: Value = http.post("https://api.assemblyai.com/v2/upload")
        .header("authorization", key).header("Content-Type", "application/octet-stream")
        .body(bytes).send()?.error_for_status()?.json()?;
    let mut body = json!({"audio_url":upload["upload_url"].as_str().context("missing audio URL")?});
    if matches!(model, "universal-2" | "best") {
        body["speech_model"] = json!(if model == "best" { "best" } else { "universal" });
    }
    let url = "https://api.assemblyai.com/v2/transcript";
    let job: Value = http.post(url).header("authorization", key).json(&body).send()?.error_for_status()?.json()?;
    let id = job["id"].as_str().context("missing transcription job")?;
    let start = std::time::Instant::now();
    while start.elapsed() < Duration::from_secs(30) {
        let data: Value = http.get(format!("{url}/{id}")).header("authorization", key)
            .timeout(Duration::from_secs(10)).send()?.error_for_status()?.json()?;
        match data["status"].as_str() {
            Some("completed") => return Ok(data["text"].as_str().context("missing transcript")?.trim().into()),
            Some("error") => bail!("AssemblyAI transcription failed"),
            _ => std::thread::sleep(Duration::from_millis(400)),
        }
    }
    bail!("AssemblyAI transcription timed out")
}

pub fn transcribe(provider: &str, model: &str, key: &str, samples: &[f32]) -> Result<String> {
    ensure!(samples.iter().any(|x| x.abs() > 0.0001), "no speech");
    if provider == "openrouter" && model.starts_with("inworld/") && model.contains("realtime") {
        return openrouter(model, key, samples);
    }
    let http = client()?;
    let bytes = wav(samples)?;
    let part = || -> Result<Part> {
        Ok(Part::bytes(bytes.clone())
            .file_name("speech.wav")
            .mime_str("audio/wav")?)
    };
    let request = match provider {
        "openai" | "groq" | "mistral" => {
            let host = match provider {
                "groq" => "api.groq.com/openai",
                "mistral" => "api.mistral.ai",
                _ => "api.openai.com",
            };
            http.post(format!("https://{host}/v1/audio/transcriptions"))
                .bearer_auth(key)
                .multipart(
                    Form::new()
                        .text("model", model.to_owned())
                        .part("file", part()?),
                )
        }
        "assemblyai" => return assembly(&http, model, key, bytes),
        "openrouter" => http.post("https://openrouter.ai/api/v1/audio/transcriptions")
            .bearer_auth(key).json(&json!({"model":model,"language":"en",
                "input_audio":{"data":STANDARD.encode(&bytes),"format":"wav"}})),
        "deepgram" => http
            .post("https://api.deepgram.com/v1/listen")
            .query(&[("model", model), ("smart_format", "true")])
            .header("authorization", format!("Token {key}"))
            .header("content-type", "audio/wav")
            .body(bytes),
        "speechmatics" => {
            let url = "https://eu1.asr.api.speechmatics.com/v2/jobs";
            let cfg = json!({"type":"transcription","transcription_config":{"language":"en","operating_point":if model.contains("enhanced"){"enhanced"}else{"standard"}}});
            let data: Value = http
                .post(url)
                .bearer_auth(key)
                .multipart(
                    Form::new()
                        .text("config", cfg.to_string())
                        .part("data_file", part()?),
                )
                .send()?
                .error_for_status()?
                .json()?;
            let id = data["id"].as_str().context("missing transcription job")?;
            for _ in 0..45 {
                std::thread::sleep(Duration::from_secs(1));
                let state: Value = http
                    .get(format!("{url}/{id}"))
                    .bearer_auth(key)
                    .send()?
                    .error_for_status()?
                    .json()?;
                match state["job"]["status"].as_str() {
                    Some("done") => {
                        return Ok(http
                            .get(format!("{url}/{id}/transcript?format=txt"))
                            .bearer_auth(key)
                            .send()?
                            .error_for_status()?
                            .text()?);
                    }
                    Some("rejected" | "deleted") => bail!("speech job rejected"),
                    _ => {}
                }
            }
            bail!("transcription timed out")
        }
        _ => bail!("unknown speech provider"),
    };
    let data: Value = request.send()?.error_for_status()?.json()?;
    Ok(data["text"]
        .as_str()
        .or_else(|| {
            data.pointer("/results/channels/0/alternatives/0/transcript")?
                .as_str()
        })
        .context("missing transcript")?
        .trim()
        .into())
}

fn speech_request(provider: &str, voice: &str, key: &str, text: &str) -> Result<reqwest::blocking::RequestBuilder> {
    ensure!(
        voice
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"-_.".contains(&c)),
        "invalid voice id"
    );
    let http = client()?;
    let req=match provider{
        "assemblyai"=>http.post("https://tts.us.assemblyai.com/v1/speech").header("authorization",key).json(&json!({"text":text,"voice_id":voice,"container":"wav","encoding":"pcm_s16le","sample_rate":24000})),
        "speechmatics"=>http.post(format!("https://preview.tts.speechmatics.com/generate/{voice}?output_format=wav_16000")).bearer_auth(key).json(&json!({"text":text})),
        "deepgram"=>http.post("https://api.deepgram.com/v1/speak").query(&[("model",voice),("encoding","linear16"),("container","wav"),("sample_rate","24000")]).header("authorization",format!("Token {key}")).json(&json!({"text":text})),
        "elevenlabs"=>http.post(format!("https://api.elevenlabs.io/v1/text-to-speech/{voice}?output_format=pcm_24000")).header("xi-api-key",key).json(&json!({"text":text,"model_id":"eleven_multilingual_v2"})),
        "openai"|"groq"=>{
            let(url,model)=if provider=="groq"{("https://api.groq.com/openai/v1/audio/speech","canopylabs/orpheus-v1-english")}else{("https://api.openai.com/v1/audio/speech","gpt-4o-mini-tts")};
            http.post(url).bearer_auth(key).json(&json!({"model":model,"input":text,"voice":voice,"response_format":"wav"}))
        }
        _=>bail!("unknown voice provider"),
    };
    Ok(req)
}

pub fn synthesize(provider: &str, voice: &str, key: &str, text: &str) -> Result<(Vec<f32>, u32)> {
    let response = speech_request(provider, voice, key, text)?.send()?.error_for_status()?;
    let format = response.headers().get("content-type").and_then(|v| v.to_str().ok()).unwrap_or_default();
    ensure!(!format.contains("mpeg") && !format.contains("mp3"), "expected WAV or PCM");
    let bytes = response.bytes()?;
    decode(
        &bytes,
        if provider == "speechmatics" {
            16000
        } else {
            24000
        },
    )
}

fn decode(bytes: &[u8], fallback: u32) -> Result<(Vec<f32>, u32)> {
    ensure!(
        !bytes.starts_with(b"ID3") && !bytes.starts_with(b"{") && !bytes.starts_with(b"<"),
        "unexpected audio format"
    );
    let (mut tag, mut bits) = (1, 16);
    let (data, rate, channels) = if bytes.starts_with(b"RIFF") {
        ensure!(bytes.get(8..12) == Some(b"WAVE"), "invalid WAV header");
        let mut pos = 12;
        let mut rate = fallback;
        let mut channels = 1;
        loop {
            let head = bytes.get(pos..pos + 8).context("invalid WAV header")?;
            let size = u32::from_le_bytes(head[4..8].try_into()?) as usize;
            pos += 8;
            if &head[..4] == b"data" {
                let end = if size == 0 { bytes.len() } else { (pos + size).min(bytes.len()) };
                break (&bytes[pos..end], rate, channels);
            }
            if &head[..4] == b"fmt " {
                let fmt = bytes.get(pos..pos + 16).context("invalid WAV format")?;
                tag = u16::from_le_bytes(fmt[..2].try_into()?);
                bits = u16::from_le_bytes(fmt[14..16].try_into()?);
                ensure!(matches!((tag,bits), (1,8 | 16 | 32) | (3,32)), "unsupported WAV format");
                channels = u16::from_le_bytes(fmt[2..4].try_into()?) as usize;
                rate = u32::from_le_bytes(fmt[4..8].try_into()?);
            }
            pos += size + (size % 2);
        }
    } else {
        (bytes, fallback, 1)
    };
    ensure!(channels > 0 && rate > 0, "invalid audio");
    let width = usize::from(bits / 8);
    ensure!(data.len() >= width * channels, "empty speech audio");
    let samples = data.chunks_exact(width * channels).map(|frame| {
        frame.chunks_exact(width).map(|b| match (tag, bits) {
            (3, 32) => f32::from_le_bytes(b.try_into().unwrap()),
            (1, 32) => i32::from_le_bytes(b.try_into().unwrap()) as f32 / 2147483648.,
            (1, 8) => (b[0] as f32 - 128.) / 128.,
            _ => i16::from_le_bytes(b.try_into().unwrap()) as f32 / 32768.,
        }).sum::<f32>() / channels as f32
    }).collect();
    Ok((samples, rate))
}

#[test]
fn streaming_wav_and_pcm() -> Result<()> {
    let mut bytes = wav(&[0.5, -0.25])?;
    bytes[40..44].fill(255);
    let (x, hz) = decode(&bytes, 24000)?;
    assert_eq!(hz, 16000);
    assert_eq!(x.len(), 2);
    assert!((x[0] - 0.5).abs() < 0.001);
    assert_eq!(decode(&bytes[44..], 24000)?.1, 24000);
    assert!(transcribe("openai", "whisper", "", &[0.; 512]).is_err());
    Ok(())
}

#[test]
fn speech_wire_contracts() -> Result<()> {
    for (p, voice, host, header, auth) in [
        ("assemblyai", "aai-carrie", "tts.us.assemblyai.com", "authorization", "test"),
        ("speechmatics", "sarah", "preview.tts.speechmatics.com", "authorization", "Bearer test"),
        ("deepgram", "aura-2-thalia-en", "api.deepgram.com", "authorization", "Token test"),
        ("elevenlabs", "Rachel", "api.elevenlabs.io", "xi-api-key", "test"),
        ("groq", "troy", "api.groq.com", "authorization", "Bearer test"),
        ("openai", "alloy", "api.openai.com", "authorization", "Bearer test"),
    ] {
        let req = speech_request(p, voice, "test", "hello")?.build()?;
        assert_eq!(req.url().host_str(), Some(host));
        assert_eq!(req.headers()[header], auth);
        let body: Value = serde_json::from_slice(req.body().unwrap().as_bytes().unwrap())?;
        assert!(body["input"] == "hello" || body["text"] == "hello");
        if p == "assemblyai" {
            assert_eq!(body["voice_id"], "aai-carrie");
            assert_eq!(body["sample_rate"], 24000);
        }
    }
    Ok(())
}

#[test]
fn stereo_and_zero_length_streaming_header() -> Result<()> {
    let mut bytes = wav(&[0.5, -0.5])?;
    bytes[22] = 2;
    bytes[40..44].fill(0);
    let (samples, rate) = decode(&bytes, 24000)?;
    assert_eq!(samples, [0.]);
    assert_eq!(rate, 16000);
    assert!(decode(&[], rate).is_err());
    Ok(())
}
