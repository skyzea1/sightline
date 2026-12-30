//! One complete command at a time. Never execute a partial streamed line.
use anyhow::{Context, Result, bail, ensure};
use regex::Regex;
pub use sightline_types::{Action, Target};
use std::{collections::HashSet, sync::LazyLock};

macro_rules! re {
    ($pattern:literal) => {{
        static RE: LazyLock<Regex> = LazyLock::new(|| Regex::new($pattern).unwrap());
        &*RE
    }};
}

pub const VERBS: &[&str] = &[
    "open",
    "focus",
    "close",
    "minimize",
    "maximize",
    "click",
    "doubleclick",
    "rightclick",
    "type",
    "press",
    "scroll",
    "drag",
    "turn",
    "hover",
    "wait",
    "expect",
    "mark",
    "draw",
    "write",
    "erase",
    "undo",
    "look",
    "goal",
    "say",
    "ask",
    "ignore",
    "done",
    "catch",
    "aim",
    "hold",
    "set",
    "watch",
    "read",
    "steer",
    "think",
    "arrange",
    "slide",
    "pairs",
    "follow",
    "rhythm",
    "play",
    "files",
    "show",
    "todo",
    "finished",
];
const ROLES: &[&str] = &[
    "button", "checkbox", "combobox", "edit", "link", "listitem", "menuitem", "radio", "slider",
    "spinner", "tab", "treeitem", "cell", "document", "text", "image", "header", "seen", "taskbar",
    "minimize", "maximize", "close", "shape",
];
const COLOURS: &[&str] = &[
    "orange", "red", "blue", "green", "yellow", "pink", "purple", "white", "black", "cyan",
];
pub fn canonical(v: &str) -> &str {
    match v {
        "findfile" => "files",
        "find" => "files",
        "dblclick" => "doubleclick",
        "double_click" => "doubleclick",
        "right_click" => "rightclick",
        "key" => "press",
        "hotkey" => "press",
        "launch" => "open",
        "activate" => "focus",
        "screenshot" => "look",
        "answer" => "done",
        "finish" => "done",
        "point" => "mark",
        "sketch" => "draw",
        "clear" => "erase",
        "minimise" => "minimize",
        "maximise" => "maximize",
        "quit" => "close",
        "exit" => "close",
        "move" => "hover",
        "mousemove" => "hover",
        "longpress" => "hold",
        "chase" => "catch",
        "select" => "set",
        "choose" => "set",
        "record" => "watch",
        "sort" => "arrange",
        "reorder" => "arrange",
        _ => v,
    }
}
fn shape(v: &str) -> &str {
    match v {
        "circle" => "circle",
        "loop" => "circle",
        "ellipse" => "circle",
        "oval" => "circle",
        "ring" => "circle",
        "box" => "box",
        "rectangle" => "box",
        "rect" => "box",
        "square" => "box",
        "underline" => "underline",
        "highlight" => "highlight",
        "cross" => "cross",
        "x" => "cross",
        "tick" => "tick",
        "check" => "tick",
        "checkmark" => "tick",
        "arrow" => "arrow",
        "line" => "line",
        "path" => "path",
        "stroke" => "path",
        "polyline" => "path",
        "curve" => "path",
        _ => "",
    }
}

pub fn split_launch_command(s: &str) -> (String, Vec<String>) {
    let mut parts = Vec::new();
    let mut part = String::new();
    let mut quote = None;
    let mut started = false;
    for c in s.trim().chars() {
        if Some(c) == quote {
            quote = None;
        } else if quote.is_none() && !started && matches!(c, '\'' | '"') {
            quote = Some(c);
            started = true;
        } else if quote.is_none() && c.is_whitespace() {
            if started {
                parts.push(std::mem::take(&mut part));
                started = false;
            }
        } else {
            part.push(c);
            started = true;
        }
    }
    if started {
        parts.push(part);
    }
    if quote.is_some() {
        parts = s.split_whitespace().map(String::from).collect();
    }
    let mut iter = parts.into_iter();
    (iter.next().unwrap_or_default(), iter.collect())
}

fn unescape(text: &str) -> String {
    re!(r"\\(.)")
        .replace_all(text, |c: &regex::Captures| match &c[1] {
            "n" => "\n".into(),
            "t" => "\t".into(),
            s => s.to_owned(),
        })
        .into_owned()
}

#[derive(Clone, Debug)]
enum Token {
    Word(String),
    Quoted(String),
    Id(u32),
    Point(f64, f64),
}
use Token::*;

fn lex(rest: &str) -> Result<Vec<Token>> {
    re!(r##""((?:[^"\\]|\\.)*)"|#([0-9]+)|(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)|(=+|[^\s"#=]+|\S)"##)
        .captures_iter(rest).map(|c|Ok(if let Some(q)=c.get(1){Quoted(unescape(q.as_str()))}
        else if let Some(i)=c.get(2){Id(i.as_str().parse()?)}
        else if c.get(3).is_some(){Point(c[3].parse()?,c[4].parse()?)}
        else {ensure!(&c[5]!="\"","unclosed quotation");Word(c[5].to_owned())})).collect()
}
impl Token {
    fn word(&self) -> String {
        match self {
            Word(s) => s.to_lowercase(),
            _ => String::new(),
        }
    }
    fn quoted(&self) -> Option<String> {
        if let Quoted(s) = self {
            Some(s.clone())
        } else {
            None
        }
    }
}

fn take_target(t: &mut Vec<Token>, v: &str) -> Result<Target> {
    let mut out = Target::default();
    while t.first().is_some_and(|s| {
        matches!(
            s.word().as_str(),
            "on" | "in" | "into" | "at" | "the" | "to" | "->"
        )
    }) {
        t.remove(0);
    }
    if t.len() > 1 {
        let w = t[0].word();
        if COLOURS.contains(&w.as_str()) && matches!(t[1].word().as_str(), "dot" | "pin" | "marker")
        {
            let i = t
                .iter()
                .position(|x| matches!(x, Point(..)))
                .context("dot needs a point")?;
            if let Point(x, y) = t[i] {
                out.point = Some((x, y));
            }
            t.drain(..=i);
            out.name = w;
            out.role = "dot".into();
            return Ok(out);
        }
        if ROLES.contains(&w.as_str()) && matches!(t[1],Quoted(_)|Id(_)){
            if matches!(t[1],Quoted(_)){out.role=w;}
            t.remove(0);
        } else if colour(&w).is_some() && re!(r"^(circle|disc|disk|ball|dot|box|square|rectangle|shape|thing|one|blob|button|area|field|apple|snake|target)s?$").is_match(&t[1].word()){
            out.name=format!("{w} {}",t[1].word());out.role="shape".into();t.drain(..2);return Ok(out)
        }
    }
    ensure!(!t.is_empty(), "missing target");
    match t.remove(0) {
        Id(id) => {
            out.id = Some(id);
            if !matches!(
                v,
                "click" | "doubleclick" | "rightclick" | "hover" | "hold" | "type" | "drag"
            ) {
                return Ok(out);
            }
            if t.len() > 1 && ROLES.contains(&t[0].word().as_str()) && matches!(t[1], Quoted(_)) {
                t.remove(0);
            }
            if let Some(s) = t.first().and_then(Token::quoted) {
                out.said = s;
                t.remove(0);
            }
        }
        Point(x, y) => {
            out.point = Some((x, y));
            return Ok(out);
        }
        Quoted(s) => out.name = s,
        _ => bail!("expected #id, quoted name or x,y"),
    }
    if t.len() > 1
        && matches!(t[0].word().as_str(), "by" | "near" | "beside" | "for")
        && let Quoted(s) = &t[1]
    {
        out.near = s.clone();
        t.drain(..2);
    }
    Ok(out)
}

fn drawing(a: &mut Action, t: Vec<Token>) -> Result<()> {
    let mut kept = vec![];
    let mut two = false;
    for (i, tok) in t.iter().enumerate() {
        let w = tok.word();
        let w = w.trim_matches([',', '.']);
        if w == "->" {
            two = true;
        } else if a.verb == "draw" && a.shape.is_empty() && !shape(w).is_empty() {
            a.shape = shape(w).into();
        } else if COLOURS.contains(&w) {
            a.colour = w.into();
        } else if let Some(size) = match w {
            "big" => Some(1.7),
            "bigger" => Some(1.7),
            "large" => Some(1.7),
            "thick" => Some(1.7),
            "thicker" => Some(1.7),
            "huge" => Some(2.6),
            "small" => Some(0.7),
            "thin" => Some(0.6),
            _ => None,
        } {
            a.size = size;
        } else if !matches!(tok, Word(_))
            || (ROLES.contains(&w) && matches!(t.get(i + 1), Some(Quoted(_))))
        {
            kept.push(tok.clone());
        }
    }
    let need = if two || matches!(a.shape.as_str(), "arrow" | "line") {
        2
    } else {
        1
    };
    let mut places = vec![];
    while !kept.is_empty() {
        if let Quoted(s) = &kept[0]
            && (if a.verb == "write" {
                a.text.is_empty()
            } else {
                places.len() >= need
            })
        {
            a.text = s
                .chars()
                .take(if a.verb == "write" { 300 } else { 200 })
                .collect();
            kept.remove(0);
            continue;
        }
        let target = take_target(&mut kept, &a.verb)?;
        if let Some(p) = target.point {
            a.points.push(p);
        }
        places.push(target);
    }
    if a.verb == "write" {
        ensure!(!a.text.is_empty(), "write needs text");
        a.verb = "draw".into();
        a.shape = "text".into();
    } else {
        ensure!(!places.is_empty(), "missing drawing target");
    }
    if a.shape.is_empty() {
        a.shape = if a.points.len() > 2 && a.verb == "draw" {
            "path"
        } else {
            "circle"
        }
        .into();
    }
    if a.shape == "path" {
        ensure!(a.points.len() >= 2, "need path points");
    } else {
        a.points.clear();
    }
    if matches!(a.shape.as_str(), "arrow" | "line") {
        ensure!(places.len() >= 2, "need two targets");
    }
    let mut it = places.into_iter();
    a.target = it.next();
    if a.verb == "draw" && a.shape != "text" {
        a.target2 = it.next();
    }
    Ok(())
}

fn colour(w: &str) -> Option<&str> {
    Some(match w {
        "violet" => "purple",
        "grey" => "gray",
        "magenta" => "pink",
        "brown" | "gray" => w,
        c if COLOURS.contains(&c) => c,
        _ => return None,
    })
}

fn key(k: &str) -> bool {
    (k.len() == 1 && k.as_bytes()[0].is_ascii_alphanumeric())
        || re!(r"^f([1-9]|1[0-9]|2[0-4])$").is_match(k)
        || matches!(
            k,
            "enter"
                | "return"
                | "tab"
                | "esc"
                | "escape"
                | "space"
                | "backspace"
                | "delete"
                | "del"
                | "insert"
                | "home"
                | "end"
                | "pageup"
                | "pagedown"
                | "up"
                | "down"
                | "left"
                | "right"
                | "ctrl"
                | "control"
                | "shift"
                | "alt"
                | "win"
                | "windows"
                | "menu"
                | "capslock"
                | "printscreen"
                | "volumeup"
                | "volumedown"
                | "mute"
                | "playpause"
                | "nexttrack"
                | "prevtrack"
                | ";"
                | "="
                | "plus"
                | ","
                | "-"
                | "minus"
                | "."
                | "/"
                | "`"
                | "["
                | "\\"
                | "]"
                | "'"
        )
}

fn wait(a: &mut Action, s: &str, q: &[String], count: Option<u32>) {
    let finish=re!(r"(?i)^(?:for |until )?(?:it |the |is |to )*(?:finish(?:ed)?|done|over|ready|progress|timer|countdown)\b").is_match(s);
    let download = re!(r"(?i)^(?:for )?(?:the )?(?:\w+ )?downloads?\b").is_match(s);
    let plain = re!(r#""[^"]*""#).replace_all(s, "");
    let n =
        re!(r"(?i)(\d+(?:\.\d+)?)\s*(m(?:in(?:ute)?s?)?\b|s(?:ec|econds?)?\b)?").captures(&plain);
    let value = n
        .as_ref()
        .and_then(|c| c[1].parse::<f64>().ok())
        .unwrap_or(if finish || download { 0. } else { 500. });
    let unit = n.as_ref().and_then(|c| c.get(2)).map_or("", |m| m.as_str());
    let secs = if unit.to_lowercase().starts_with('m') {
        value * 60.
    } else {
        value
    };
    if finish || download {
        a.words
            .push(if finish { "finish" } else { "download" }.into());
        if finish {
            a.text = q.first().cloned().unwrap_or_default();
        }
        a.amount = secs.min(3600.) as u32;
    } else if s.starts_with('"') {
        a.text = q.first().cloned().unwrap_or_default();
        a.amount = count.unwrap_or(0).min(120);
    } else if !unit.is_empty() {
        a.amount = if secs < 1. {
            (value * 1000.) as u32
        } else {
            secs.min(600.) as u32 * 1000
        };
    } else {
        a.amount = (if value <= 20. && !s.contains("ms") {
            value * 1000.
        } else {
            value
        })
        .min(20000.) as u32;
    }
}

pub fn parse(line: &str) -> Result<Option<Action>> {
    let raw = line.trim();
    let clean = re!(r"^(?:[-*]|\d+[.)])\s+").replace(raw, "");
    let text = clean.trim_matches('\x60').trim();
    if text.is_empty()
        || text.starts_with("//")
        || text.starts_with("# ")
        || raw.starts_with("\x60\x60\x60")
    {
        return Ok(None);
    }
    let (head, rest) = text.split_once(' ').unwrap_or((text, ""));
    let head = head.trim_end_matches(':').to_lowercase();
    let mut v = canonical(&head);
    let mut rest = rest.trim().to_string();
    if !shape(v).is_empty() && v != "x" {
        rest = format!("{v} {rest}");
        v = "draw";
    }
    ensure!(VERBS.contains(&v), "unknown action");
    let mut a = Action {
        verb: v.into(),
        raw: raw.into(),
        size: 1.,
        ..Default::default()
    };
    if matches!(v, "show" | "say" | "done") {
        let s = rest.strip_prefix('"').unwrap_or(&rest);
        a.text = unescape(s.strip_suffix('"').unwrap_or(s));
        ensure!(v == "done" || !a.text.is_empty(), "missing answer");
        return Ok(Some(a));
    }
    let mut t = lex(&rest)?;
    let q: Vec<_> = t.iter().filter_map(Token::quoted).collect();
    let w: Vec<_> = t
        .iter()
        .map(Token::word)
        .filter(|w| !w.is_empty())
        .collect();
    let count = w.iter().find_map(|s| s.parse::<u32>().ok());
    let plain = rest.trim_matches('"');
    let value = if t.len() == 1 && !q.is_empty() {
        &q[0]
    } else {
        plain
    };
    if matches!(v, "open" | "focus" | "close" | "minimize" | "maximize")
        && t.len() > 1
        && matches!(t[0], Quoted(_))
    {
        bail!("one window per command")
    }
    match v {
        "draw" | "mark" | "write" => drawing(&mut a, t)?,
        "todo" => {
            a.words = q
                .iter()
                .map(|s| s.trim().to_owned())
                .filter(|s| !s.is_empty())
                .collect()
        }
        "finished" => {
            a.words = re!(r"\d+")
                .find_iter(&rest)
                .map(|m| m.as_str().into())
                .collect();
            ensure!(!a.words.is_empty(), "missing subtask");
        }
        "goal" | "ask" | "open" | "focus" => {
            ensure!(!value.is_empty(), "missing text");
            a.text = if v == "open" && re!(r"(?i)^[a-z]:\\").is_match(plain) {
                plain.replace("\\\\", "\\")
            } else {
                value.into()
            };
        }
        "close" | "minimize" | "maximize" => {
            if v == "close"
                && let Some(m) =
                    re!(r"(?i)^(?:(?:the|this|current)\s+)?tab\b\s*(.*)$").captures(&rest)
            {
                a.words.push("tab".into());
                a.text = m[1].trim_matches('"').into();
            } else {
                let s = value.strip_prefix("window ").unwrap_or(value);
                if !matches!(
                    s.to_lowercase().as_str(),
                    "it" | "this" | "that" | "window" | "this window"
                ) {
                    a.text = s.into();
                }
            }
        }
        "look" | "erase" | "undo" | "ignore" | "read" => {}
        "think" => a.text = plain.into(),
        "files" => a.text = q.first().cloned().unwrap_or_else(|| plain.into()),
        "hover" => {
            t.retain(|tok| !matches!(tok.word().as_str(), "slow" | "slowly"));
            a.amount = u32::from(w.iter().any(|s| matches!(s.as_str(), "slow" | "slowly")));
            let place = re!(
                r"\b(?:(?:top|bottom|upper|lower)[\s-]*(?:left|right)|top|bottom|left|right|middle|cent(?:er|re)|lowest|highest|upper|lower|task[\s-]?bar|dock)\b"
            );
            let s = plain.to_lowercase();
            let bare = t.iter().all(|tok| matches!(tok, Word(_)));
            if bare
                && let Some(n) = count
                && let Some(m) = re!(r"\b(left|right|up|down)\b").find(&s)
            {
                a.target = Some(Target {
                    role: "by".into(),
                    name: m.as_str().into(),
                    ..Default::default()
                });
                a.amount = n;
            } else if let Some(m) = place.find(&s)
                && (bare || m.as_str() == s)
            {
                let name = m
                    .as_str()
                    .replace('-', " ")
                    .replace("upper", "top")
                    .replace("highest", "top")
                    .replace("lower", "bottom")
                    .replace("lowest", "bottom")
                    .replace("centre", "middle")
                    .replace("center", "middle")
                    .replace("task bar", "taskbar")
                    .replace("dock", "taskbar");
                a.target = Some(Target {
                    role: "place".into(),
                    name,
                    ..Default::default()
                });
            } else {
                a.target = Some(take_target(&mut t, v)?);
            }
        }
        "click" | "doubleclick" | "rightclick" => {
            let first = take_target(&mut t, v)?;
            t.retain(|s| s.word() != ",");
            ensure!(
                t.is_empty()
                    || (v == "click"
                        && (first.id.is_some() || first.point.is_some() && first.role != "dot")
                        && t.iter().all(|s| matches!(s, Id(_) | Point(..)))),
                "unexpected text after click"
            );
            a.target = Some(first);
            while !t.is_empty() {
                a.more.push(take_target(&mut t, v)?);
            }
        }
        "hold" | "set" => {
            let mut first = take_target(&mut t, v)?;
            if v == "hold" {
                a.amount = (t
                    .iter()
                    .find_map(|x| x.word().parse::<f64>().ok())
                    .unwrap_or(1.)
                    .min(30.)
                    * 1000.) as u32;
            } else {
                if first.id.is_some()
                    && t.len() > 1
                    && let Quoted(s) = &t[0]
                {
                    first.said = s.clone();
                    t.remove(0);
                }
                a.text = t.iter().find_map(Token::quoted).unwrap_or_else(|| {
                    t.iter()
                        .filter_map(|x| {
                            if let Word(s) = x
                                && !matches!(x.word().as_str(), "to" | "=" | "is" | "at")
                            {
                                Some(s.clone())
                            } else {
                                None
                            }
                        })
                        .collect::<Vec<_>>()
                        .join(" ")
                });
                ensure!(!a.text.is_empty(), "missing value");
            }
            a.target = Some(first);
        }
        "type" => {
            ensure!(!q.is_empty(), "missing quoted text");
            let idx = if matches!(t[0], Quoted(_))
                && (q.len() == 1
                    || t.get(1)
                        .is_some_and(|s| matches!(s.word().as_str(), "in" | "into")))
            {
                0
            } else {
                t.len() - 1
            };
            a.text = t
                .remove(idx)
                .quoted()
                .context("unexpected text after type")?;
            if !t.is_empty() {
                a.target = Some(take_target(&mut t, v)?);
            }
            ensure!(t.is_empty(), "one field per command");
        }
        "press" => {
            let times = re!(r"\s+x?(\d+)(?:\s+times)?$").captures(value);
            a.amount = times
                .as_ref()
                .and_then(|m| m[1].parse::<u32>().ok())
                .unwrap_or(1)
                .clamp(1, 50);
            a.text =
                value[..times.map_or(value.len(), |m| m.get(0).unwrap().start())].replace(' ', "");
            let combo = a.text.to_lowercase();
            ensure!(
                !combo.is_empty()
                    && combo
                        .split('+')
                        .all(|k| key(k) || k.is_empty() && combo.ends_with('+')),
                "unknown key"
            );
        }
        "turn" => {
            a.text = w
                .iter()
                .find_map(|s| {
                    Some(match s.as_str() {
                        "right" | "east" => "east",
                        "left" | "west" => "west",
                        "up" | "north" => "north",
                        "down" | "south" => "south",
                        _ => return None,
                    })
                })
                .context("missing direction")?
                .into();
            a.amount = count.unwrap_or(1).clamp(1, 8);
        }
        "scroll" => {
            a.text = w
                .iter()
                .find(|s| matches!(s.as_str(), "up" | "down" | "left" | "right"))
                .cloned()
                .unwrap_or_default();
            if let Some(i) = (0..t.len()).find(|&i| {
                matches!(t[i], Quoted(_))
                    && t[i.saturating_sub(2)..i]
                        .iter()
                        .any(|s| matches!(s.word().as_str(), "to" | "until"))
            }) {
                let dest = t.remove(i).quoted().unwrap();
                ensure!(!dest.trim().is_empty(), "empty destination");
                a.words = vec!["to".into(), dest];
            } else if let Some(edge) = w
                .iter()
                .find(|s| matches!(s.as_str(), "top" | "bottom" | "start" | "end" | "beginning"))
            {
                a.words.push("end".into());
                if a.text.is_empty() || matches!(edge.as_str(), "top" | "bottom") {
                    a.text = if matches!(edge.as_str(), "bottom" | "end") {
                        "down"
                    } else {
                        "up"
                    }
                    .into();
                }
            } else {
                ensure!(!a.text.is_empty(), "missing direction");
                a.amount = count.unwrap_or(5).clamp(1, 50);
            }
            t.retain(|s| !matches!(s, Word(_)));
            if !t.is_empty() {
                a.target = Some(take_target(&mut t, v)?);
            }
        }
        "pairs" | "arrange" | "drag" | "follow" => {
            while t.iter().any(|x| !matches!(x, Word(_))) {
                a.more.push(take_target(&mut t, v)?);
            }
            ensure!(a.more.len() >= 2, "need two targets");
            if v == "pairs" {
                ensure!(
                    a.more.len() >= 4 && a.more.len().is_multiple_of(2),
                    "missing pairs"
                );
            }
            if matches!(v, "drag" | "follow") {
                a.target = Some(a.more.remove(0));
                a.target2 = a.more.pop();
            }
        }
        "wait" => wait(&mut a, &rest, &q, count),
        "expect" => {
            a.text = q.first().context("missing quoted expectation")?.clone();
            if w.first()
                .is_some_and(|s| matches!(s.as_str(), "window" | "gone"))
            {
                a.words.push(w[0].clone());
            } else if w.iter().any(|s| s.contains('!')) {
                bail!("use expect gone")
            } else if w
                .iter()
                .any(|s| matches!(s.as_str(), "=" | "==" | "is" | "contains"))
            {
                a.text = t
                    .last()
                    .and_then(Token::quoted)
                    .context("missing expected value")?;
                a.target = Some(take_target(&mut t, v)?);
                a.words.push("value".into());
            } else if q.len() > 1 {
                a.target = Some(Target {
                    name: q[1].clone(),
                    ..Default::default()
                });
                a.words.push("beside".into());
            } else {
                a.words.push("text".into());
            }
        }
        "slide" => {
            a.words = rest
                .replace(['"', ','], " ")
                .split_whitespace()
                .map(String::from)
                .collect();
            ensure!(
                matches!(a.words.len(), 4 | 6 | 8 | 9 | 12 | 15 | 16)
                    && a.words.iter().any(|s| s == "-")
                    && a.words.iter().collect::<HashSet<_>>().len() == a.words.len(),
                "invalid tiles"
            );
        }
        "rhythm" => {
            let mut iter = rest
                .split_whitespace()
                .map(|x| x.trim_matches(['"', ',']).to_lowercase());
            let kind = match iter.next().as_deref() {
                Some("ring" | "rings" | "circle" | "circles") => "rings",
                Some("lane" | "lanes" | "columns") => "lanes",
                _ => bail!("expected lanes or rings"),
            };
            let mut keys: Vec<_> = iter
                .filter(|k| !matches!(k.as_str(), "keys" | "with" | "and" | "mouse" | "click"))
                .collect();
            ensure!(
                keys.iter().all(|k| key(k))
                    && keys.iter().collect::<HashSet<_>>().len() == keys.len()
                    && (if kind == "lanes" {
                        (2..=10).contains(&keys.len())
                    } else {
                        keys.len() <= 4
                    }),
                "invalid rhythm keys"
            );
            keys.insert(0, kind.into());
            a.words = keys;
        }
        "play" => a.amount = count.unwrap_or(0).min(30),
        "watch" => {
            a.amount = re!(r"\d+(?:\.\d+)?")
                .find(&rest)
                .and_then(|m| m.as_str().parse::<f64>().ok())
                .unwrap_or(10.)
                .min(60.) as u32
        }
        "catch" | "steer" | "aim" => {
            let s = rest.to_lowercase();
            let colours: Vec<_> = s
                .split(|c: char| !c.is_alphabetic())
                .filter_map(colour)
                .collect();
            if v == "steer" {
                ensure!(colours.len() >= 2, "need two colours");
                a.words = vec![colours[0].into(), colours[1].into()];
                a.amount = count.unwrap_or(1).min(50);
            } else if v == "catch" {
                a.text = (*colours.first().context("missing colour")?).into();
                a.amount = count.unwrap_or(0).min(100);
            } else {
                a.text = colours.first().copied().unwrap_or_default().into();
                a.amount = count.unwrap_or(0);
                let kind = w
                    .iter()
                    .find(|s| matches!(s.as_str(), "track" | "shoot"))
                    .cloned();
                ensure!(
                    rest.is_empty()
                        || !a.text.is_empty()
                        || count.is_some()
                        || kind.is_some()
                        || s.contains("around"),
                    "unknown aim mode"
                );
                a.words.push(kind.unwrap_or_else(|| "auto".into()));
                if s.contains("around") {
                    a.words.push("around".into());
                }
            }
        }
        _ => bail!("unhandled command"),
    }
    Ok(Some(a))
}

#[derive(Default)]
pub struct Lines {
    pending: String,
    speech: String,
}

impl Lines {
    pub fn push(&mut self, part: &str) -> Vec<String> {
        self.pending.push_str(part);
        let mut lines = vec![];
        while let Some(end) = self.pending.find('\n') {
            let line: String = self.pending.drain(..=end).collect();
            let line = line.trim_end();
            if !self.speech.is_empty() || re!(r#"(?i)^\s*(show|say|done)\s*:?\s*""#).is_match(line){
                if !self.speech.is_empty(){self.speech.push_str("\\n");}
                self.speech.push_str(line);
                if self.speech.ends_with('"')&&!self.speech.ends_with("\\\"")&&self.speech.matches('"').count()>1 {lines.push(std::mem::take(&mut self.speech));}
            }else if let Some(m)=re!(r"(?i)^(\s*(?:double)?click\s.+?)[\s,;]+(?:and\s+|then\s+)+((?:aim|rhythm)\b.*?)(?:\s+(?:as|on|in) the next line)?[\s.]*$").captures(line) && m[1].matches('"').count().is_multiple_of(2){
                lines.extend([m[1].to_owned(),m[2].to_owned()]);
            }else{lines.push(line.to_string());}
        }
        lines
    }
    pub fn finish(mut self) -> Vec<String> {
        let mut out = if self.pending.is_empty() {
            vec![]
        } else {
            self.push("\n")
        };
        if !self.speech.is_empty() {
            self.speech.push('"');
            out.push(self.speech);
        }
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn action(s: &str) -> Action {
        parse(s).unwrap().unwrap()
    }
    #[test]
    fn vocabulary() {
        let examples = [
            "open app",
            "focus app",
            "close",
            "minimize",
            "maximize",
            "click #1",
            "doubleclick #1",
            "rightclick #1",
            "type \"a\"",
            "press ctrl++",
            "scroll bottom",
            "drag #1 -> #2",
            "turn east",
            "hover taskbar",
            "wait 2",
            "expect \"a\"",
            "mark #1",
            "draw circle #2",
            "write \"a\"",
            "erase",
            "undo",
            "look",
            "goal abc",
            "say hi",
            "ask abc",
            "ignore",
            "done",
            "catch red",
            "aim",
            "hold #2",
            "set #2 on",
            "watch",
            "read",
            "steer green -> red",
            "think",
            "arrange #1 #2",
            "slide 1 2 3 -",
            "pairs #1 #2 #3 #4",
            "follow #1 -> #2",
            "rhythm lanes a b",
            "play",
            "files",
            "show hi",
            "todo \"one\"",
            "finished 1",
        ];
        assert_eq!(examples.len(), VERBS.len());
        for (s, v) in examples.into_iter().zip(VERBS) {
            assert_eq!(action(s).verb, if *v == "write" { "draw" } else { *v });
        }
        for (alias, v) in [
            ("findfile", "files"),
            ("find", "files"),
            ("dblclick", "doubleclick"),
            ("double_click", "doubleclick"),
            ("right_click", "rightclick"),
            ("key", "press"),
            ("hotkey", "press"),
            ("launch", "open"),
            ("activate", "focus"),
            ("screenshot", "look"),
            ("answer", "done"),
            ("finish", "done"),
            ("point", "mark"),
            ("sketch", "draw"),
            ("clear", "erase"),
            ("minimise", "minimize"),
            ("maximise", "maximize"),
            ("quit", "close"),
            ("exit", "close"),
            ("move", "hover"),
            ("mousemove", "hover"),
            ("longpress", "hold"),
            ("chase", "catch"),
            ("select", "set"),
            ("choose", "set"),
            ("record", "watch"),
            ("sort", "arrange"),
            ("reorder", "arrange"),
        ] {
            assert_eq!(canonical(alias), v);
        }
    }
    #[test]
    fn bad_input() {
        for bad in [
            "fly away",
            "click Save",
            "press foo",
            "type hello",
            "scroll sideways",
            "expect",
            "mark",
            "draw path 1,2",
            "draw arrow #3",
            "write 5,5",
            "click \"Save",
            "click #1 say hi",
            "expect \"a\" != \"b\"",
        ] {
            assert!(parse(bad).is_err(), "{bad}");
        }
        for s in ["", "\x60\x60\x60", "// note"] {
            assert!(parse(s).unwrap().is_none());
        }
    }
    #[test]
    fn targets() {
        assert_eq!(
            action(r#"- click button "OK""#).target.unwrap().role,
            "button"
        );
        assert_eq!(
            action("2. click 640, 360").target.unwrap().point,
            Some((640., 360.))
        );
        assert_eq!(action("press ctrl + s").text, "ctrl+s");
        assert_eq!(action(r#"type #3 "a \"b\"\nc""#).text, "a \"b\"\nc");
        assert_eq!(action("type \"hi\" into #3").target.unwrap().id, Some(3));
        assert_eq!(
            action("type \"Bob\" into \"Name\"").target.unwrap().name,
            "Name"
        );
        assert_eq!(action("scroll down 5 #4").amount, 5);
        assert_eq!(action("scroll to \"abc\"").words, ["to", "abc"]);
        assert_eq!(action("draw path 1,2 3,4 5,6 green").points.len(), 3);
        assert_eq!(action("expect #3=\"x\"").text, "x");
        assert_eq!(action("close it").text, "");
    }
    #[test]
    fn units() {
        for (s, n) in [
            ("wait 2", 2000),
            ("wait 500", 500),
            ("wait 2 seconds", 2000),
            ("wait 15ms", 15),
            ("wait \"Loaded\" 30", 30),
            ("wait download 90", 90),
            ("wait finish \"file2\" 10 min", 600),
        ] {
            assert_eq!(action(s).amount, n, "{s}");
        }
    }
    #[test]
    fn launch() {
        let a = action(r#"launch "chrome --guest https://www.youtube.com""#);
        assert_eq!(
            split_launch_command(&a.text),
            (
                "chrome".into(),
                vec!["--guest".into(), "https://www.youtube.com".into()]
            )
        );
        assert_eq!(
            split_launch_command(r#""C:\Program Files\app.exe" 'a b'"#).0,
            r"C:\Program Files\app.exe"
        );
    }
    #[test]
    fn stream() {
        let mut l = Lines::default();
        assert!(l.push("cli").is_empty());
        assert_eq!(l.push("ck #3\nsay \"Hello\n"), ["click #3"]);
        assert_eq!(l.push("there\"\ndone"), ["say \"Hello\\nthere\""]);
        assert_eq!(l.finish(), ["done"]);
    }
}
