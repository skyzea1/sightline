use super::cache::*;
use super::providers::*;
use super::*;
use std::io::{Read, Write};

#[test]
fn adapter_matrix() {
    let clean = json!({"messages":[{"role":"system","content":"sys"},{"role":"assistant","content":"answer"},{"role":"user","content":"task"}]});
    for p in PROVIDERS {
        let mut v = clean.clone();
        let h = cache_adapter(p.id, p.model, "auto", "id", &mut v);
        match p.id {
            "fireworks" => {
                assert_eq!(h["x-session-affinity"], "sightline-id");
                assert_eq!(v, clean);
            }
            "openai" | "codex" => assert_eq!(v["prompt_cache_key"], "sightline-id"),
            "anthropic" => {
                for i in 0..2 {
                    assert_eq!(
                        v["messages"][i]["content"][0]["cache_control"]["type"],
                        "ephemeral"
                    );
                }
            }
            _ => {
                assert!(h.is_empty());
                assert_eq!(v, clean);
            }
        }
    }
    for (p, m, mode) in [
        ("openrouter", "anthropic/claude", "auto"),
        ("custom", "x", "anthropic"),
    ] {
        let mut v = clean.clone();
        cache_adapter(p, m, mode, "id", &mut v);
        assert!(v.to_string().contains("cache_control"));
        assert_eq!(v["messages"][2], clean["messages"][2]);
    }
}

#[test]
fn usage_variants() {
    let mut h = HeaderMap::new();
    h.insert("Fireworks-Cached-Prompt-Tokens", "33".parse().unwrap());
    for v in [
        json!({"prompt_tokens_details":{"cached_tokens":4}}),
        json!({"prompt_cache_hit_tokens":"4"}),
        json!({"cache_read_input_tokens":4}),
        json!({"cachedContentTokenCount":4}),
        json!({"usageMetadata":{"cachedContentTokenCount":4}}),
        json!({"cached_tokens":4}),
        json!({"cachedInputTokens":4}),
        json!({"input_tokens_details":{"cached_tokens":4}}),
    ] {
        assert_eq!(cached_tokens(&v, &h), 4);
    }
    assert_eq!(cached_tokens(&json!({}), &h), 33);
}

#[test]
fn packet_limits() {
    let mut u = Usage {
        first: Some(Duration::from_secs(10)),
        last: Duration::from_millis(10080),
        output: 8,
        packets: 1,
        ..Default::default()
    };
    assert_eq!(u.tps(), None);
    u.packets = 2;
    assert_eq!(u.tps(), Some(100.));
    u.output = 10000;
    assert_eq!(u.tps(), Some(2500.));
    u.output = 7;
    assert_eq!(u.tps(), None);
    u.output = 50;
    u.last = Duration::from_millis(10079);
    assert_eq!(u.tps(), None);
}

#[test]
fn ui_delta() {
    let s = "window\n1\n2\n3\n4\n5\n6\n7\n8\n9\n10";
    assert_eq!(delta(s, s), UNCHANGED);
    let t = s.replace("8\n9\n10", "a\nb\nc");
    assert!(delta(s, &t).contains("7 unchanged controls omitted"));
    let t = t.replace('7', "d");
    assert_eq!(delta(s, &t), t);
    let t = s.replace("window", "other");
    assert_eq!(delta(s, &t), t);
}

#[test]
fn stable_prefix_and_compaction() {
    let mut h = History::default();
    for i in 0..20 {
        h.append(json!("a".repeat(2000)), &i.to_string())
    }
    let old = h.messages.clone();
    assert!(h.compact("sys", &Value::Null, 20000).is_none());
    assert_eq!(
        serde_json::to_vec(&old).unwrap(),
        serde_json::to_vec(&h.messages).unwrap()
    );
    assert!(h.compact("sys", &Value::Null, 10000).is_some());
    assert_eq!(h.messages[2..], old[30..]);
    assert!(
        h.messages[0]["content"]
            .as_str()
            .unwrap()
            .starts_with("<compacted_history>")
    );
}

#[test]
fn discovery_and_effort() {
    assert_eq!(budget(200000, "auto"), 183616);
    assert_eq!(budget(128000, "64k"), 64000);
    assert_eq!(context("openai", "gpt-5", &json!({})), 400000);
    let m=Model::from_row("fireworks",&json!({"id":"accounts/fireworks/models/abc","num_ctx":"8192","supported_efforts":["none","low","high"]})).unwrap();
    assert_eq!(m.title, "abc");
    assert_eq!(m.context, 8192);
    assert_eq!(nearest("medium", &m.efforts), "low");
    assert_eq!(
        levels_of("deepseek", "deepseek-flash"),
        ["none", "low", "high", "max"]
    );
    assert!(levels_of("anthropic", "haiku").is_empty());
    assert_eq!(switches("openrouter", "low")["reasoning"]["effort"], "low");
    assert_eq!(switches("deepseek", "high")["thinking"]["type"], "enabled");
    assert_eq!(switches("groq", "medium")["reasoning_effort"], "medium");
}

#[test]
fn event_dialects() -> Result<()> {
    for (delta, end) in [
        (
            json!({"type":"response.output_text.delta","delta":"abc"}),
            json!({"type":"response.completed","response":{"usage":{"output_tokens":8}}}),
        ),
        (
            json!({"type":"content_block_delta","delta":{"text":"abc"}}),
            json!({"type":"message_stop"}),
        ),
    ] {
        let mut emit = |_: &str| Ok(());
        let mut stream = Stream::new(Instant::now(), &mut emit);
        let data = format!(": keepalive\r\n\r\ndata: {delta}\r\n\r\ndata: {end}\n\n");
        stream.read(
            BufReader::with_capacity(2, data.as_bytes()),
            &HeaderMap::new(),
        )?;
        assert_eq!(stream.answer, "abc");
    }
    Ok(())
}

#[test]
fn retry_unsupported_image() -> Result<()> {
    let listener = std::net::TcpListener::bind("127.0.0.1:0")?;
    let url = format!("http://{}", listener.local_addr()?);
    let server = std::thread::spawn(move || {
        for first in [true, false] {
            let (mut socket, _) = listener.accept().unwrap();
            let mut r = BufReader::new(&socket);
            let mut n = 0;
            for line in r.by_ref().lines().map_while(std::result::Result::ok) {
                if line.is_empty() {
                    break;
                }
                if let Some(size) = line.to_lowercase().strip_prefix("content-length: ") {
                    n = size.parse().unwrap();
                }
            }
            let mut data = vec![0; n];
            r.read_exact(&mut data).unwrap();
            let v: Value = serde_json::from_slice(&data).unwrap();
            assert_eq!(v["messages"][1]["content"].is_array(), first);
            let (status, payload) = if first {
                ("400 Bad Request", "")
            } else {
                (
                    "200 OK",
                    "data: {\"choices\":[{\"delta\":{\"content\":\"look\"}}]}\n\ndata: [DONE]\n\n",
                )
            };
            write!(
                socket,
                "HTTP/1.1 {status}\r\nConnection: close\r\nContent-Length: {}\r\n\r\n{payload}",
                payload.len()
            )
            .unwrap();
        }
    });
    let mut session = Session::new(
        Endpoint {
            name: "custom".into(),
            url,
            model: "a".into(),
            mode: "clean".into(),
            effort: String::new(),
            key: String::new(),
            responses: false,
        },
        "auto".into(),
    )?;
    let id = session.id.clone();
    session.stream("s", "task", "screen", Some("abcd"), |s| {
        assert_eq!(s, "look");
        Ok(())
    })?;
    assert_eq!(id, session.id);
    assert!(!session.vision);
    session.reset();
    assert_ne!(id, session.id);
    server.join().unwrap();
    Ok(())
}

#[test]
fn metadata_and_titles() {
    let router = "accounts/fireworks/routers/fast";
    let m = Model::from_row(
        "fireworks",
        &json!({"id":router,"supported_reasoning_efforts":["high","none"]}),
    )
    .unwrap();
    assert_eq!(m.id, router);
    assert_eq!(m.title, "fast");
    assert_eq!(m.efforts, ["none", "high"]);
    let m = Model::from_row(
        "openrouter",
        &json!({"id":"a:b","reasoning":{"supported_efforts":null,"mandatory":true}}),
    )
    .unwrap();
    assert!(m.efforts.contains(&"max".to_string()) && !m.efforts.contains(&"none".to_string()));
    assert!(
        Model::from_row(
            "gemini",
            &json!({"id":"models/gemini-4","supports_thinking":false})
        )
        .unwrap()
        .efforts
        .is_empty()
    );
    assert!(Model::from_row("openai", &json!({"id":"whisper-1"})).is_none());
}
