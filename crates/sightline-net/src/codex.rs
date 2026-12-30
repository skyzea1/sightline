//! Use the existing signed-in Codex app server. No tools, workspace or shell access.
use super::*;
use std::{
    io::Write,
    os::windows::process::CommandExt,
    process::{Child, Command, Stdio},
    sync::mpsc,
};

struct Server {
    child: Child,
    rx: mpsc::Receiver<String>,
    seq: u32,
    deadline: Instant,
}
impl Drop for Server {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}
impl Server {
    fn open() -> Result<Self> {
        let mut child = Command::new("codex.exe")
            .args([
                "app-server",
                "--stdio",
                "-c",
                "model_provider=\"openai\"",
                "-c",
                "web_search=\"disabled\"",
                "-c",
                "mcp_servers={}",
                "-c",
                "project_doc_max_bytes=0",
                "--disable",
                "apps",
                "--disable",
                "plugins",
                "--disable",
                "hooks",
                "--disable",
                "shell_tool",
            ])
            .env_remove("OPENAI_API_KEY")
            .env_remove("CODEX_API_KEY")
            .env_remove("OPENAI_BASE_URL")
            .creation_flags(0x08000000)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()?;
        let stdout = child.stdout.take().context("app server unavailable")?;
        let (tx, rx) = mpsc::channel();
        std::thread::spawn(move || {
            for line in BufReader::new(stdout)
                .lines()
                .map_while(std::result::Result::ok)
            {
                if tx.send(line).is_err() {
                    break;
                }
            }
        });
        let mut server = Self {
            child,
            rx,
            seq: 0,
            deadline: Instant::now() + Duration::from_secs(180),
        };
        server.call("initialize",json!({"clientInfo":{"name":"sightline","version":env!("CARGO_PKG_VERSION")},"capabilities":{"experimentalApi":true}}))?;
        server.send(json!({"method":"initialized"}))?;
        Ok(server)
    }
    fn send(&mut self, v: Value) -> Result<()> {
        writeln!(
            self.child.stdin.as_mut().context("no app-server input")?,
            "{v}"
        )?;
        Ok(())
    }
    fn read(&self) -> Result<Value> {
        let line = self
            .rx
            .recv_timeout(self.deadline.saturating_duration_since(Instant::now()))?;
        Ok(serde_json::from_str(&line)?)
    }
    fn call(&mut self, method: &str, params: Value) -> Result<Value> {
        self.seq += 1;
        self.send(json!({"method":method,"id":self.seq,"params":params}))?;
        loop {
            let v = self.read()?;
            if v["id"] == self.seq {
                ensure!(v["error"].is_null(), "Codex request failed");
                return Ok(v["result"].clone());
            }
        }
    }
}
pub(super) fn models() -> Result<Value> {
    Server::open()?.call("model/list", json!({}))
}
pub(super) fn run(
    e: &Endpoint,
    system: &str,
    history: &History,
    user: &Value,
    stream: &mut Stream<'_>,
) -> Result<()> {
    let mut server = Server::open()?;
    let mut options = json!({"ephemeral":true,"modelProvider":"openai","sandbox":"read-only","approvalPolicy":"never","environments":[],"baseInstructions":system});
    if e.model != "default" {
        options["model"] = json!(e.model);
    }
    let thread = server.call("thread/start", options)?["thread"]["id"].clone();
    let mut prompt = String::new();
    for m in &history.messages {
        prompt.push_str(&format!("{}: {}\n", m["role"], cache::text(&m["content"])));
    }
    prompt.push_str(&cache::text(user));
    let mut input = vec![json!({"type":"text","text":prompt})];
    if let Some(url) = user.pointer("/1/image_url/url") {
        input.push(json!({"type":"image","url":url}));
    }
    let mut params = json!({"threadId":thread,"input":input});
    if !e.effort.is_empty() {
        params["effort"] = json!(e.effort);
    }
    let turn = server.call("turn/start", params)?["turn"]["id"].clone();
    loop {
        let v = server.read()?;
        let p = &v["params"];
        if p["threadId"] != thread {
            continue;
        }
        match v["method"].as_str() {
            Some("item/agentMessage/delta") => {
                stream.piece(p["delta"].as_str().unwrap_or_default())?
            }
            Some("thread/tokenUsage/updated") => stream
                .usage
                .merge(&p["tokenUsage"]["last"], &HeaderMap::new()),
            Some("turn/completed") if p["turn"]["id"] == turn => {
                ensure!(p["turn"]["status"] == "completed", "Codex turn incomplete");
                return Ok(());
            }
            _ => {}
        }
    }
}
