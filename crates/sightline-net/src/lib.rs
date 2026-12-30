//! Blocking network worker. Keep network calls off the UI thread.
#![cfg(windows)]
pub mod cache;
mod codex;
pub mod providers;
#[cfg(test)]
mod tests;
use anyhow::{Context, Result, bail, ensure};
pub use cache::{History, Usage};
pub use providers::{Endpoint, Model, PROVIDERS};
use reqwest::{
    blocking::{Client, RequestBuilder},
    header::HeaderMap,
};
use serde_json::{Value, json};
use std::{
    io::{BufRead, BufReader},
    time::{Duration, Instant},
};

pub struct Session {
    http: Client,
    pub endpoint: Endpoint,
    pub id: String,
    pub history: History,
    pub vision: bool,
    pub context: u64,
    pub memory: String,
    pub notice: Option<String>,
}
impl Session {
    pub fn new(endpoint: Endpoint, memory: String) -> Result<Self> {
        let context = cache::context(&endpoint.name, &endpoint.model, &Value::Null);
        Ok(Self {
            http: Client::builder()
                .redirect(reqwest::redirect::Policy::none())
                .connect_timeout(Duration::from_secs(10))
                .timeout(Duration::from_secs(180))
                .build()?,
            endpoint,
            id: uuid::Uuid::new_v4().to_string(),
            history: History::default(),
            vision: true,
            context,
            memory,
            notice: None,
        })
    }
    pub fn reset(&mut self) {
        self.id = uuid::Uuid::new_v4().to_string();
        self.history = History::default();
        self.notice = None;
    }
    fn auth(&self, req: RequestBuilder) -> RequestBuilder {
        let e = &self.endpoint;
        if e.name == "anthropic" {
            req.header("x-api-key", &e.key)
                .header("anthropic-version", "2023-06-01")
        } else if e.key.is_empty() {
            req
        } else {
            req.bearer_auth(&e.key)
        }
    }
    pub fn models(&self) -> Result<Vec<Model>> {
        let e = &self.endpoint;
        let rows: Value = if e.name == "codex" {
            codex::models()?
        } else {
            self.auth(self.http.get(format!("{}/models", e.url)))
                .timeout(Duration::from_secs(15))
                .send()?
                .error_for_status()?
                .json()?
        };
        Ok(rows["data"]
            .as_array()
            .context("missing model list")?
            .iter()
            .filter_map(|r| Model::from_row(&e.name, r))
            .collect())
    }
    pub fn discover(&mut self) -> Result<()> {
        let models = self.models()?;
        let selected = if self.endpoint.model.is_empty() {
            models.first()
        } else {
            models.iter().find(|m| m.id == self.endpoint.model)
        };
        if let Some(m) = selected {
            self.endpoint.model = m.id.clone();
            self.context = m.context;
            self.endpoint.effort = providers::nearest(&self.endpoint.effort, &m.efforts).into();
        }
        Ok(())
    }

    fn wire(&self, system: &str, user: &Value) -> Result<RequestBuilder> {
        let e = &self.endpoint;
        let mut messages = self.history.messages.clone();
        messages.push(json!({"role":"user","content":user}));
        let mut body = providers::switches(&e.name, &e.effort);
        body["model"] = json!(e.model);
        body["stream"] = json!(true);
        let path = if e.responses {
            for msg in &mut messages {
                if let Some(parts) = msg["content"].as_array_mut() {
                    for part in parts {
                        if part["type"] == "image_url" {
                            *part =
                                json!({"type":"input_image","image_url":part["image_url"]["url"]});
                        } else {
                            part["type"] = json!("input_text");
                        }
                    }
                }
            }
            body = json!({"instructions":system,"model":e.model,"input":messages,"stream":true,"store":false});
            if !e.effort.is_empty() {
                body["reasoning"] = json!({"effort":e.effort});
            }
            "responses"
        } else if e.name == "anthropic" {
            for msg in &mut messages {
                if let Some(parts) = msg["content"].as_array_mut() {
                    for part in parts {
                        if part["type"] == "image_url" {
                            let data = part["image_url"]["url"]
                                .as_str()
                                .and_then(|s| s.split_once(','))
                                .context("invalid image")?
                                .1;
                            *part = json!({"type":"image","source":{"type":"base64","media_type":"image/jpeg","data":data}});
                        }
                    }
                }
            }
            body["system"] = json!(system);
            body["messages"] = json!(messages);
            body["max_tokens"] = json!(4096);
            "messages"
        } else {
            messages.insert(0, json!({"role":"system","content":system}));
            body["messages"] = json!(messages);
            if e.name != "custom" || e.mode != "clean" {
                body["stream_options"] = json!({"include_usage":true});
            }
            if matches!(e.name.as_str(), "ollama" | "lmstudio") {
                body["temperature"] = json!(0);
            }
            if e.name == "openrouter" {
                body["provider"] = json!({"sort":"latency"});
            }
            "chat/completions"
        };
        let hints = cache::cache_adapter(&e.name, &e.model, &e.mode, &self.id, &mut body);
        let mut request = self.auth(self.http.post(format!("{}/{path}", e.url)));
        for (name, value) in hints {
            request = request.header(name, value);
        }
        Ok(request.json(&body))
    }

    pub fn stream(
        &mut self,
        system: &str,
        task: &str,
        screen: &str,
        jpeg: Option<&str>,
        mut emit: impl FnMut(&str) -> Result<()>,
    ) -> Result<Usage> {
        let start = Instant::now();
        let image = jpeg.filter(|_| self.vision);
        let mut user = observation(task, &cache::delta(&self.history.screen, screen), image);
        self.notice =
            self.history
                .compact(system, &user, cache::budget(self.context, &self.memory));
        if self.notice.is_some() {
            user = observation(task, screen, image);
        }
        let mut stream = Stream::new(start, &mut emit);
        if self.endpoint.name == "codex" {
            codex::run(&self.endpoint, system, &self.history, &user, &mut stream)?;
        } else {
            let mut response = self.wire(system, &user)?.send()?;
            if image.is_some() && matches!(response.status().as_u16(), 400 | 415 | 422) {
                user = observation(task, screen, None);
                response = self.wire(system, &user)?.send()?.error_for_status()?;
                self.vision = false;
            }
            let response = response.error_for_status()?;
            let headers = response.headers().clone();
            stream.read(BufReader::new(response), &headers)?;
        }
        ensure!(!stream.answer.is_empty(), "empty model reply");
        self.history.append(user, &stream.answer);
        self.history.screen = screen.into();
        stream.usage.elapsed = start.elapsed();
        if stream.usage.output == 0 {
            stream.usage.output = cache::estimate(&stream.answer);
        }
        Ok(stream.usage)
    }
}

fn observation(task: &str, screen: &str, image: Option<&str>) -> Value {
    let text = format!("{task}\n{screen}");
    if let Some(jpg) = image {
        json!([{"type":"text","text":text},{"type":"image_url","image_url":{"url":format!("data:image/jpeg;base64,{jpg}")}}])
    } else {
        json!(text)
    }
}

struct Stream<'a> {
    start: Instant,
    answer: String,
    usage: Usage,
    emit: &'a mut dyn FnMut(&str) -> Result<()>,
}
impl<'a> Stream<'a> {
    fn new(start: Instant, emit: &'a mut dyn FnMut(&str) -> Result<()>) -> Self {
        Self {
            start,
            emit,
            usage: Usage::default(),
            answer: String::new(),
        }
    }
    fn piece(&mut self, s: &str) -> Result<()> {
        if !s.is_empty() {
            let now = self.start.elapsed();
            self.usage.first.get_or_insert(now);
            self.usage.last = now;
            self.usage.packets += 1;
            self.answer.push_str(s);
            (self.emit)(s)?;
        }
        Ok(())
    }
    fn event(&mut self, data: &str, headers: &HeaderMap) -> Result<bool> {
        if data.trim() == "[DONE]" {
            return Ok(true);
        }
        let v: Value = serde_json::from_str(data)?;
        let kind = v["type"].as_str().unwrap_or_default();
        if !v["error"].is_null()
            || matches!(kind, "error" | "response.failed" | "response.incomplete")
        {
            bail!("model stream failed")
        }
        for usage in [
            &v["usage"],
            &v["message"]["usage"],
            &v["response"]["usage"],
            &v["usageMetadata"],
        ] {
            if !usage.is_null() {
                self.usage.merge(usage, headers);
            }
        }
        let choice = v["choices"].get(0).unwrap_or(&Value::Null);
        if choice["finish_reason"] == "length" {
            bail!("model reply cut short")
        }
        let text = match kind {
            "response.output_text.delta" => &v["delta"],
            "content_block_delta" => &v["delta"]["text"],
            _ => &choice["delta"]["content"],
        };
        if let Some(piece) = text.as_str() {
            self.piece(piece)?;
        }
        Ok(matches!(kind, "response.completed" | "message_stop"))
    }
    fn read(&mut self, reader: impl BufRead, headers: &HeaderMap) -> Result<()> {
        let mut data = String::new();
        for line in reader.lines() {
            let line = line?;
            if let Some(payload) = line.strip_prefix("data:") {
                if !data.is_empty() {
                    data.push('\n');
                }
                data.push_str(payload.trim_start());
            } else if line.is_empty() && !data.is_empty() {
                if self.event(&data, headers)? {
                    if self.usage.cached == 0 {
                        self.usage.cached = cache::cached_tokens(&Value::Null, headers);
                    }
                    return Ok(());
                }
                data.clear();
            }
        }
        ensure!(
            !data.is_empty() && self.event(&data, headers)?,
            "stream ended before completion"
        );
        Ok(())
    }
}
