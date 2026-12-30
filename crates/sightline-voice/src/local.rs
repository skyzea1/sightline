use super::*;
use ort::{
    session::Session,
    value::{DynValue, Tensor},
};
use sha2::{Digest, Sha256};
use sightline_secrets::atomic_write;
use std::{
    collections::HashMap,
    fs,
    io::{Cursor, Read},
    path::{Path, PathBuf},
};
use windows::Win32::System::Threading::{GetCurrentProcess, SetProcessWorkingSetSize};

const RUNTIME: &str = "https://api.nuget.org/v3-flatcontainer/microsoft.ml.onnxruntime/1.22.1/microsoft.ml.onnxruntime.1.22.1.nupkg";
const DLL: &str = "7788f3f38e9a339003f7d7e1bf47f928287cf409bb5273273149e1282fbf503f";
const MOON: &str = "https://huggingface.co/onnx-community/moonshine-tiny-ONNX/resolve/a6da1241cd305dcd64eab1edbd615f2bb9aabb95/";
const KOKORO: &str = "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/kokoro-int8-multi-lang-v1_0.tar.bz2";
const VOICE_FILES: [&str; 5] = [
    "model.int8.onnx",
    "voices.bin",
    "tokens.txt",
    "lexicon-us-en.txt",
    "lexicon-gb-en.txt",
];
const MODEL_FILES: [(&str, &str); 3] = [
    (
        "onnx/encoder_model_quantized.onnx",
        "c6fc4b7bc5af75c0591fd157a1f3829b533d18e9769a888fd95a62e470dd4f4a",
    ),
    (
        "onnx/decoder_model_merged_quantized.onnx",
        "eed87831c3a6103534aae7d47a5d485025c659a1323901513961c39fe8a1a367",
    ),
    (
        "tokenizer.json",
        "7b913404bdd039af4756783218af4440bc07fb7d6d8258d677e34f95b3ec416f",
    ),
];
fn digest(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
}
fn download(url: &str, hash: &str) -> Result<Vec<u8>> {
    let mut data = vec![];
    reqwest::blocking::Client::builder()
        .timeout(Duration::from_secs(240))
        .build()?
        .get(url)
        .send()?
        .error_for_status()?
        .take(180_000_000)
        .read_to_end(&mut data)?;
    ensure!(digest(&data) == hash, "voice model checksum failed");
    Ok(data)
}

fn runtime(root: &Path) -> Result<()> {
    let file = root.join("models/onnxruntime.dll");
    if !file.try_exists()? {
        let zip = download(
            RUNTIME,
            "7b091e012dcfef2f9cc965f2252041101b1840c748ffbc1c18ba047bd6508b1c",
        )?;
        let mut archive = zip::ZipArchive::new(Cursor::new(zip))?;
        let mut bytes = Vec::new();
        archive
            .by_name("runtimes/win-x64/native/onnxruntime.dll")?
            .read_to_end(&mut bytes)?;
        ensure!(digest(&bytes) == DLL, "incorrect inference runtime");
        atomic_write(&file, &bytes)?;
    }
    ensure!(
        file.is_absolute() && digest(&fs::read(&file)?) == DLL,
        "invalid inference runtime"
    );
    ort::init_from(file.to_str().context("unsupported runtime path")?).commit()?;
    Ok(())
}
fn builder() -> Result<ort::session::builder::SessionBuilder> {
    Ok(Session::builder()?
        .with_intra_threads(1)?
        .with_memory_pattern(false)?)
}
pub struct Vad {
    session: Session,
    tail: [f32; 64],
    h: Vec<f32>,
    c: Vec<f32>,
}
pub const SILERO: &[u8] = include_bytes!("../../../sightline/silero_vad_v6.onnx");
impl Vad {
    pub fn load(root: &Path) -> Result<Self> {
        runtime(root)?;
        Ok(Self {
            session: builder()?.commit_from_memory(SILERO)?,
            tail: [0.; 64],
            h: vec![0.; 128],
            c: vec![0.; 128],
        })
    }
    pub fn probability(&mut self, frame: &[f32]) -> Result<f32> {
        ensure!(frame.len() == 512, "expected 32 ms");
        let x = Tensor::from_array(([1, 576], [self.tail.as_slice(), frame].concat()))?;
        self.tail.copy_from_slice(&frame[448..]);
        let result=self.session.run(ort::inputs!["input"=>x,"h"=>Tensor::from_array(([1,1,128],self.h.clone()))?,"c"=>Tensor::from_array(([1,1,128],self.c.clone()))?])?;
        self.h
            .copy_from_slice(result[1].try_extract_tensor::<f32>()?.1);
        self.c
            .copy_from_slice(result[2].try_extract_tensor::<f32>()?.1);
        Ok(result[0].try_extract_tensor::<f32>()?.1[0])
    }
}

struct Moonshine {
    encoder: Session,
    decoder: Session,
    vocab: HashMap<i64, Vec<u8>>,
}
impl Moonshine {
    fn load(root: &Path) -> Result<Self> {
        runtime(root)?;
        let dir = root.join("speech_model");
        for (file, hash) in MODEL_FILES {
            let path = dir.join(file.trim_start_matches("onnx/"));
            if !path.try_exists()? {
                atomic_write(&path, &download(&format!("{MOON}{file}"), hash)?)?;
            }
            ensure!(digest(&fs::read(path)?) == hash, "invalid Moonshine file");
        }
        let tokenizer: Value = serde_json::from_slice(&fs::read(dir.join("tokenizer.json"))?)?;
        let mut vocab = HashMap::new();
        for (piece, id) in tokenizer["model"]["vocab"]
            .as_object()
            .context("invalid vocabulary")?
        {
            let bytes =
                if let Some(code) = piece.strip_prefix("<0x").and_then(|s| s.strip_suffix('>')) {
                    vec![u8::from_str_radix(code, 16)?]
                } else {
                    piece.replace('▁', " ").into_bytes()
                };
            vocab.insert(id.as_i64().context("invalid token id")?, bytes);
        }
        for entry in tokenizer["added_tokens"].as_array().into_iter().flatten() {
            if let Some(id) = entry["id"].as_i64() {
                vocab.remove(&id);
            }
        }
        Ok(Self {
            encoder: builder()?.commit_from_file(dir.join("encoder_model_quantized.onnx"))?,
            decoder: builder()?
                .commit_from_file(dir.join("decoder_model_merged_quantized.onnx"))?,
            vocab,
        })
    }
    fn hear(&mut self, audio: &[f32]) -> Result<String> {
        let input = Tensor::from_array(([1, audio.len()], audio.to_vec()))?;
        let heard = self.encoder.run(ort::inputs!["input_values"=>input])?;
        let mut past: HashMap<String, DynValue> = HashMap::new();
        for input in &self.decoder.inputs {
            if input.name.starts_with("past") {
                let shape = input
                    .input_type
                    .tensor_shape()
                    .context("invalid decoder shape")?;
                past.insert(
                    input.name.clone(),
                    Tensor::<f32>::from_array(([1i64, shape[1], 0, shape[3]], vec![]))?.into_dyn(),
                );
            }
        }
        let mut token = 1i64;
        let mut text = vec![];
        for step in 0..audio.len() * 65 / 160000 + 8 {
            let ids = Tensor::from_array(([1, 1], vec![token]))?.into_dyn();
            let use_cache = Tensor::from_array(([1], vec![step > 0]))?.into_dyn();
            let mut feeds: Vec<(&str, &DynValue)> =
                past.iter().map(|(k, v)| (k.as_str(), v)).collect();
            feeds.extend([
                ("input_ids", &ids),
                ("encoder_hidden_states", &heard[0]),
                ("use_cache_branch", &use_cache),
            ]);
            let mut out = self.decoder.run(feeds)?;
            let logits = out["logits"].try_extract_tensor::<f32>()?.1;
            token = logits
                .iter()
                .enumerate()
                .max_by(|a, b| a.1.total_cmp(b.1))
                .context("empty logits")?
                .0 as i64;
            if token == 2 {
                break;
            }
            if let Some(bytes) = self.vocab.get(&token) {
                text.extend_from_slice(bytes);
            }
            for (name, v) in &mut past {
                if step == 0 || name.contains(".decoder.") {
                    *v = out
                        .remove(name.replace("past_key_values", "present"))
                        .context("missing key/value state")?;
                }
            }
        }
        Ok(String::from_utf8_lossy(&text).trim().into())
    }
}

struct Kokoro {
    net: Session,
    styles: Vec<u8>,
    tokens: HashMap<char, i64>,
    dir: PathBuf,
}
impl Kokoro {
    fn load(root: &Path) -> Result<Self> {
        runtime(root)?;
        let dir = root.join("voice_model");
        if !VOICE_FILES.iter().all(|f| dir.join(f).is_file()) {
            let raw = download(
                KOKORO,
                "986f8279096a8feeba7debbb229c9d878cb52caed46ad53279b2a0557bf121d7",
            )?;
            let mut tar = tar::Archive::new(bzip2::read::BzDecoder::new(Cursor::new(raw)));
            for item in tar.entries()? {
                let file = item?;
                let path = file.path()?.to_path_buf();
                if file.header().entry_type().is_file()
                    && let Some(name) = path.file_name().and_then(|s| s.to_str())
                    && VOICE_FILES.contains(&name)
                {
                    let mut data = vec![];
                    file.take(200_000_000).read_to_end(&mut data)?;
                    atomic_write(&dir.join(name), &data)?;
                }
            }
        }
        let tokens = fs::read_to_string(dir.join("tokens.txt"))?
            .lines()
            .filter_map(|s| {
                let (k, n) = s.rsplit_once(' ')?;
                Some((k.chars().next().unwrap_or(' '), n.parse().ok()?))
            })
            .collect();
        Ok(Self {
            net: builder()?.commit_from_file(dir.join("model.int8.onnx"))?,
            styles: fs::read(dir.join("voices.bin"))?,
            tokens,
            dir,
        })
    }
    fn speak(&mut self, voice: &str, text: &str) -> Result<Vec<f32>> {
        let index = match voice {
            "af_bella" => 2,
            "af_nicole" => 6,
            "am_fenrir" => 14,
            "am_michael" => 16,
            "am_puck" => 18,
            "bf_emma" => 21,
            "bm_george" => 26,
            _ => 3,
        };
        let file = if voice.starts_with('b') {
            "lexicon-gb-en.txt"
        } else {
            "lexicon-us-en.txt"
        };
        let words = fs::read_to_string(self.dir.join(file))?;
        let dict: HashMap<_, _> = words.lines().filter_map(|s| s.split_once(' ')).collect();
        let signs = natural(text)
            .to_lowercase()
            .split_whitespace()
            .map(|w| {
                dict.get(w)
                    .map(|s| s.replace(' ', ""))
                    .unwrap_or_else(|| w.into())
            })
            .collect::<Vec<_>>()
            .join(" ");
        let ids: Vec<_> = signs
            .chars()
            .filter_map(|c| self.tokens.get(&c).copied())
            .collect();
        let mut sound = vec![];
        for part in ids.chunks(480) {
            let start = (index * 510 + part.len()) * 1024;
            let style: Vec<f32> = self
                .styles
                .get(start..start + 1024)
                .context("invalid style")?
                .as_chunks::<4>()
                .0
                .iter()
                .map(|s| f32::from_le_bytes(*s))
                .collect();
            let tokens = [&[0i64][..], part, &[0]].concat();
            let result=self.net.run(ort::inputs!["tokens"=>Tensor::from_array(([1,tokens.len()],tokens))?,"style"=>Tensor::from_array(([1,256],style))?,"speed"=>Tensor::from_array(([1],vec![1.1f32]))?])?;
            sound.extend_from_slice(result[0].try_extract_tensor::<f32>()?.1);
        }
        Ok(sound)
    }
}

#[derive(Default)]
pub struct Models {
    moon: Option<Moonshine>,
    voice: Option<Kokoro>,
}
impl Models {
    pub fn transcribe(&mut self, root: &Path, audio: &[f32]) -> Result<String> {
        if self.moon.is_none() {
            self.moon = Some(Moonshine::load(root)?);
        }
        self.moon.as_mut().unwrap().hear(audio)
    }
    pub fn synthesize(&mut self, root: &Path, voice: &str, text: &str) -> Result<Vec<f32>> {
        if self.voice.is_none() {
            self.voice = Some(Kokoro::load(root)?);
        }
        self.voice.as_mut().unwrap().speak(voice, text)
    }
    pub fn unload(&mut self) {
        self.moon = None;
        self.voice = None;
        unsafe {
            let _ = SetProcessWorkingSetSize(GetCurrentProcess(), usize::MAX, usize::MAX);
        }
    }
    pub fn delete(&mut self, root: &Path) -> Result<()> {
        self.unload();
        for path in MODEL_FILES
            .map(|(f, _)| {
                root.join("speech_model")
                    .join(f.trim_start_matches("onnx/"))
            })
            .into_iter()
            .chain(VOICE_FILES.map(|f| root.join("voice_model").join(f)))
        {
            if path.try_exists()? {
                fs::remove_file(path)?;
            }
        }
        Ok(())
    }
}

#[test]
fn silero_silence() -> Result<()> {
    if let Some(dir) = std::env::var_os("RUNNER_TEMP") {
        let mut vad = Vad::load(&PathBuf::from(dir).join("voice-test"))?;
        for _ in 0..10 {
            assert!(vad.probability(&[0.; 512])? < 0.5);
        }
    }
    Ok(())
}
