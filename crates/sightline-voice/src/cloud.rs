use super::*;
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

pub fn transcribe(provider: &str, model: &str, key: &str, samples: &[f32]) -> Result<String> {
    ensure!(samples.iter().any(|x| x.abs() > 0.0001), "no speech");
    if provider == "openrouter" {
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
        "assemblyai" => http
            .post("https://sync.assemblyai.com/transcribe")
            .header("authorization", key)
            .header("X-AAI-Model", model)
            .multipart(Form::new().part("file", part()?)),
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

pub fn synthesize(provider: &str, voice: &str, key: &str, text: &str) -> Result<(Vec<f32>, u32)> {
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
    let bytes = req.send()?.error_for_status()?.bytes()?;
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
        !bytes.starts_with(b"ID3") && !bytes.starts_with(b"{"),
        "unexpected audio format"
    );
    let (data, rate, channels) = if bytes.starts_with(b"RIFF") {
        let mut pos = 12;
        let mut rate = fallback;
        let mut channels = 1;
        loop {
            let head = bytes.get(pos..pos + 8).context("invalid WAV header")?;
            let size = u32::from_le_bytes(head[4..8].try_into()?) as usize;
            pos += 8;
            if &head[..4] == b"data" {
                break (&bytes[pos..(pos + size).min(bytes.len())], rate, channels);
            }
            if &head[..4] == b"fmt " {
                let fmt = bytes.get(pos..pos + 16).context("invalid WAV format")?;
                ensure!(fmt[0] == 1 && fmt[14] == 16, "expected 16-bit PCM");
                channels = u16::from_le_bytes(fmt[2..4].try_into()?) as usize;
                rate = u32::from_le_bytes(fmt[4..8].try_into()?);
            }
            pos += size + (size % 2);
        }
    } else {
        (bytes, fallback, 1)
    };
    ensure!(channels > 0 && rate > 0, "invalid audio");
    let samples = data
        .as_chunks::<2>()
        .0
        .iter()
        .step_by(channels)
        .map(|b| i16::from_le_bytes(*b) as f32 / 32768.)
        .collect();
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
