use super::*;
use regex::Regex;
use sightline_script::split_launch_command;
use sightline_win::{
    Pattern, Point, Reader, Window,
    input::{self, Button},
    overlay::{Command as Paint, Options, Overlay},
    windows,
};
use std::{path::PathBuf, process::Command, sync::LazyLock};

pub(crate) struct Desktop {
    mode: sightline_win::pointer::Mode,
    reader: Reader,
    pub pin: Option<Window>,
    overlay: Option<Overlay>,
    last: Option<u32>,
    bubble: (String, u8),
}
fn address(c: &Control) -> bool {
    static BAR: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new("(?i)address and search|address bar|search or enter address|omnibox|url bar")
            .unwrap()
    });
    c.role == "edit" && BAR.is_match(&c.name)
}
fn chrome(w: Window) -> bool {
    w.class().starts_with("Chrome_WidgetWin")
}
fn shortcut(scene: &Scene, combo: &str) -> Option<u32> {
    let controls = &scene.controls;
    let found = match combo {
        "ctrl+t" => controls.iter().find(|c| {
            c.role == "button" && matches!(c.name.to_lowercase().as_str(), "new tab" | "add tab")
        }),
        "ctrl+l" => controls.iter().find(|c| address(c)),
        "ctrl+w" if controls.iter().filter(|c| c.role == "tab").count() > 1 => {
            let tab = controls.iter().find(|c| c.role == "tab" && c.selected)?;
            controls.iter().find(|c| {
                let (x, y) = c.bounds.center();
                let b = tab.bounds;
                c.role == "button"
                    && matches!(c.name.to_lowercase().as_str(), "close" | "close tab")
                    && (b.0..b.2).contains(&x)
                    && (b.1..b.3).contains(&y)
            })
        }
        _ => None,
    };
    found.map(|c| c.id)
}
fn resolve<'a>(scene: &'a Scene, target: &Target) -> Result<(Option<&'a Control>, Point)> {
    if let Some((x, y)) = target.point {
        let b = scene.bounds;
        ensure!(
            (0.0..=1000.0).contains(&x) && (0.0..=1000.0).contains(&y),
            "point outside image"
        );
        return Ok((
            None,
            (
                b.0 + (x * (b.width() - 1) as f64 / 1000.).round() as i32,
                b.1 + (y * (b.height() - 1) as f64 / 1000.).round() as i32,
            ),
        ));
    }
    let name = target.name.to_lowercase();
    let near = target.near.to_lowercase();
    let mut matches: Vec<_> = scene
        .controls
        .iter()
        .filter(|c| {
            if let Some(id) = target.id {
                return id == c.id;
            }
            (target.role.is_empty() || c.role == target.role)
                && !name.is_empty()
                && c.name.to_lowercase().contains(&name)
        })
        .collect();
    if matches.len() > 1 && matches.iter().any(|c| c.name.to_lowercase() == name) {
        matches.retain(|c| c.name.to_lowercase() == name);
    }
    if !near.is_empty() {
        let anchor = scene
            .controls
            .iter()
            .find(|c| c.name.to_lowercase().contains(&near))
            .context("nearby label unavailable")?
            .bounds
            .center();
        matches.sort_by_key(|c| {
            let (x, y) = c.bounds.center();
            x.abs_diff(anchor.0).saturating_add(y.abs_diff(anchor.1))
        });
    } else {
        ensure!(matches.len() <= 1, "ambiguous target, use an id");
    }
    let c = *matches.first().context("target not found")?;
    ensure!(
        target.said.is_empty() || c.name.to_lowercase().contains(&target.said.to_lowercase()),
        "control changed"
    );
    Ok((Some(c), c.bounds.center()))
}
fn browser_path(program: &str) -> PathBuf {
    let suffix = match program.to_lowercase().trim_end_matches(".exe") {
        "chrome" => r"Google\Chrome\Application\chrome.exe",
        "edge" | "msedge" => r"Microsoft\Edge\Application\msedge.exe",
        "brave" => r"BraveSoftware\Brave-Browser\Application\brave.exe",
        "firefox" => r"Mozilla Firefox\firefox.exe",
        _ => return program.into(),
    };
    for key in ["ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"] {
        if let Some(root) = std::env::var_os(key) {
            let path = PathBuf::from(root).join(suffix);
            if path.is_file() {
                return path;
            }
        }
    }
    program.into()
}

impl Desktop {
    pub fn new(s: &Settings) -> Result<Self> {
        let on = |k| !matches!(s.get(k), Some("0" | "off" | "false"));
        let opts = Options {
            cursor: on("SIGHTLINE_GHOST_CURSOR"),
            badge: on("SIGHTLINE_GHOST_LABEL"),
            glow: on("SIGHTLINE_WINDOW_GLOW"),
        };
        Ok(Self {
            mode: sightline_win::pointer::Mode::parse(s.get("SIGHTLINE_CURSOR_MODE")),
            reader: Reader::start()?,
            pin: None,
            overlay: Overlay::start(opts).ok(),
            last: None,
            bubble: Default::default(),
        })
    }
    fn paint(&self, c: Paint) {
        if let Some(o) = &self.overlay {
            o.send(c);
        }
    }
    pub fn done(&self) {
        self.paint(Paint::Done);
    }
    pub fn pin(&mut self, w: Window) {
        if self.pin != Some(w) {
            self.last = None;
            self.bubble = Default::default();
        }
        self.pin = Some(w);
        self.paint(Paint::Pin(w));
    }
    pub fn scene(&self) -> Result<Scene> {
        let w = self.pin.context("no window selected")?;
        let bounds = w.bounds()?;
        Ok(self.reader.scene(w).unwrap_or_else(|_| Scene {
            hwnd: w.id,
            title: w.title(),
            bounds,
            controls: vec![],
        }))
    }
    fn focus(&mut self, title: &str) -> Result<bool> {
        let name = title.to_lowercase();
        ensure!(!name.is_empty(), "missing title");
        let list = windows()?;
        if let Some(&w) = list
            .iter()
            .find(|w| w.title().to_lowercase().contains(&name))
        {
            self.pin(w);
            return Ok(true);
        }
        for w in list.into_iter().filter(|&w| chrome(w)) {
            if let Ok(scene) = self.reader.scene(w)
                && let Some(c) = scene
                    .controls
                    .iter()
                    .find(|c| c.role == "tab" && c.name.to_lowercase().contains(&name))
            {
                self.reader
                    .apply(w, c.id, Pattern::Invoke)?
                    .context("background_unavailable")?;
                self.pin(w);
                return Ok(true);
            }
        }
        Ok(false)
    }
    fn open(&mut self, what: &str, io: &dyn Ui) -> Result<()> {
        let (prog, args) = if std::path::Path::new(what).is_file() {
            (what.to_string(), vec![])
        } else {
            split_launch_command(what)
        };
        ensure!(!prog.is_empty(), "missing application");
        let path = browser_path(&prog);
        let before = windows()?;
        let child = Command::new(path).args(&args).spawn()?;
        // Only a new HWND or a new process can satisfy an explicit launch.
        self.pin = None;
        self.last = None;
        self.done();
        for _ in 0..60 {
            interruptible(100, io)?;
            let fresh: Vec<_> = windows()?
                .into_iter()
                .filter(|w| !before.contains(w))
                .collect();
            if let Some(&w) = fresh.iter().find(|w| w.pid == child.id()).or_else(|| {
                fresh.iter().find(|w| {
                    chrome(**w)
                        && matches!(
                            prog.to_lowercase().as_str(),
                            "chrome" | "edge" | "msedge" | "brave"
                        )
                })
            }) {
                self.pin(w);
                return Ok(());
            }
        }
        bail!("launched, but no new window identified. Use focus with its title")
    }
    fn invoke(&mut self, w: Window, c: &Control) -> Result<bool> {
        let name = c.name.to_lowercase();
        if matches!(
            name.as_str(),
            "allow on every visit" | "allow this time" | "don't allow" | "dont allow"
        ) {
            if self.bubble.0 != name {
                self.bubble = (name, 0);
            }
            self.bubble.1 = self.bubble.1.saturating_add(1);
            ensure!(self.bubble.1 <= 2, "Chrome popup needs 1 click");
        }
        Ok(self.reader.apply(w, c.id, Pattern::Invoke)?.is_some())
    }

    pub fn execute(&mut self, a: &Action, io: &dyn Ui) -> Result<String> {
        ensure!(!io.stopped(), "stopped");
        let v = a.verb.as_str();
        if v == "open"
            || v == "focus"
            || v == "click" && a.target.as_ref().is_some_and(|t| t.role == "taskbar")
        {
            let name = a.target.as_ref().map_or(&a.text, |t| &t.name);
            if v != "open" && self.focus(name)? {
                return Ok(format!("pinned {name}"));
            }
            ensure!(v != "focus", "no matching window or tab");
            ensure!(
                io.confirm(&format!("Sightline wants to launch\n{name}")),
                "launch declined"
            );
            self.open(name, io)?;
            return Ok("opened and pinned".into());
        }
        if v == "wait" && a.words.is_empty() && a.text.is_empty() {
            interruptible(a.amount, io)?;
            return Ok("waited".into());
        }
        if matches!(
            v,
            "look" | "goal" | "think" | "read" | "ignore" | "todo" | "finished" | "say" | "show"
        ) {
            return Ok(a.text.clone());
        }
        if matches!(v, "erase" | "undo") {
            self.paint(Paint::Clear);
            return Ok("cleared".into());
        }
        let w = self.pin.context("select a window first")?;
        let scene = self.scene()?;
        let target = a.target.as_ref().map(|t| resolve(&scene, t)).transpose()?;
        let (c, p) = target.unwrap_or((None, scene.bounds.center()));
        let name = c.map_or("", |c| &c.name);
        if risky(a, c)
            && !io.confirm(&format!(
                "Sightline wants to {} \"{}\"\nin \"{}\"\n{}",
                a.verb, name, scene.title, a.raw
            ))
        {
            bail!("action declined")
        }
        ensure!(!io.stopped() && w.exists(), "target closed or stopped");
        let ghost = |typing| Paint::Move(p, c.map(|c| c.bounds), typing);
        match v {
            "minimize" => w.minimize()?,
            "close" => {
                ensure!(
                    a.text.is_empty()
                        || scene.title.to_lowercase().contains(&a.text.to_lowercase()),
                    "refusing to close another window"
                );
                if !a.words.is_empty() {
                    let id = shortcut(&scene, "ctrl+w").context("cannot close the last tab")?;
                    self.reader
                        .apply(w, id, Pattern::Invoke)?
                        .context("background_unavailable")?;
                } else {
                    w.close()?;
                    self.pin = None;
                    self.done();
                }
            }
            "click" | "doubleclick" | "rightclick" => {
                ensure!(a.more.is_empty(), "use one click per line");
                if self.mode.background() {
                    self.paint(ghost(false));
                }
                if self.mode.background()
                    && v == "click"
                    && let Some(control) = c
                    && self.invoke(w, control)?
                {
                    return Ok("invoked".into());
                }
                self.mode.click(
                    w,
                    p,
                    if v == "rightclick" {
                        Button::Right
                    } else {
                        Button::Left
                    },
                    if v == "doubleclick" { 2 } else { 1 },
                    || io.stopped(),
                )?;
            }
            "hover" => {
                self.paint(ghost(false));
                input::post_hover(w, p)?;
            }
            "drag" => {
                let mut via = vec![];
                for t in a.more.iter().chain(a.target2.iter()) {
                    via.push(resolve(&scene, t)?.1);
                }
                if let Some(slider) = c.filter(|c| c.role == "slider")
                    && let Some(end) = via.last()
                {
                    let b = slider.bounds;
                    let fraction = (end.0 - b.0) as f64 / b.width().max(1) as f64;
                    if self
                        .reader
                        .apply(w, slider.id, Pattern::Range(fraction))?
                        .is_some()
                    {
                        return Ok("slider adjusted".into());
                    }
                }
                input::post_drag(w, p, &via)?;
            }
            "set" if c.is_some_and(|c| c.role == "slider") => {
                self.reader
                    .apply(
                        w,
                        c.unwrap().id,
                        Pattern::Range(a.text.trim_end_matches('%').parse::<f64>()? / 100.),
                    )?
                    .context("background_unavailable")?;
            }
            "type" | "set" => {
                let field = c
                    .or_else(|| {
                        if a.target.is_none() {
                            scene
                                .controls
                                .iter()
                                .find(|c| Some(c.id) == self.last)
                                .or_else(|| {
                                    scene
                                        .controls
                                        .iter()
                                        .find(|c| c.focused && c.role == "edit")
                                })
                        } else {
                            None
                        }
                    })
                    .context("select an editable field first")?;
                ensure!(!field.password, "protected field requires manual entry");
                let xy = field.bounds.center();
                self.paint(Paint::Move(xy, Some(field.bounds), true));
                self.last = Some(field.id);
                if self
                    .reader
                    .apply(w, field.id, Pattern::Value(a.text.clone()))?
                    .is_none()
                {
                    input::post_type(w, &a.text, Some(xy))?;
                }
                for _ in 0..4 {
                    interruptible(60, io)?;
                    if self.reader.apply(w, field.id, Pattern::Read)?.as_deref()
                        == Some(a.text.as_str())
                    {
                        return Ok(format!("confirmed field #{} by readback", field.id));
                    }
                }
                bail!("value unconfirmed. Inspect the field before retrying")
            }
            "press" => {
                let combo = a.text.to_lowercase();
                if chrome(w) && matches!(combo.as_str(), "ctrl+l" | "ctrl+t" | "ctrl+w") {
                    let id =
                        shortcut(&scene, &combo).context("background_key_chord_unavailable")?;
                    if combo == "ctrl+l" {
                        self.last = Some(id);
                    } else {
                        self.reader
                            .apply(w, id, Pattern::Invoke)?
                            .context("background_unavailable")?;
                        self.last = None;
                    }
                    if let Some(c) = scene.controls.iter().find(|c| c.id == id) {
                        self.paint(Paint::Move(c.bounds.center(), Some(c.bounds), false));
                    }
                } else {
                    for _ in 0..a.amount {
                        ensure!(!io.stopped(), "stopped");
                        input::post_key(w, &combo)?;
                    }
                }
            }
            "scroll" => {
                let n = if a.amount == 0 { 5 } else { a.amount as i32 };
                let (dx, dy) = match a.text.as_str() {
                    "left" => (-n, 0),
                    "right" => (n, 0),
                    "up" => (0, n),
                    _ => (0, -n),
                };
                match a.words.first().map(String::as_str) {
                    Some("end") => input::post_scroll_edge(w, p, dy < 0)?,
                    Some("to") => {
                        for _ in 0..24 {
                            if contains(&self.scene()?, &a.words[1]) {
                                return Ok("found".into());
                            }
                            input::post_scroll(w, p, dx, dy)?;
                            interruptible(180, io)?;
                        }
                        bail!("scroll target not found")
                    }
                    _ => input::post_scroll(w, p, dx, dy)?,
                }
            }
            "mark" | "draw" => self.paint(Paint::Mark(
                c.map_or(Rect(p.0 - 12, p.1 - 12, p.0 + 12, p.1 + 12), |c| c.bounds),
                a.text.clone(),
            )),
            "wait" | "expect" => {
                let end = std::time::Instant::now()
                    + std::time::Duration::from_secs(if v == "expect" {
                        0
                    } else if a.amount == 0 {
                        30
                    } else {
                        u64::from(a.amount)
                    });
                loop {
                    let now = self.scene()?;
                    let met = match a.words.first().map(String::as_str) {
                        Some("window") => now.title.to_lowercase().contains(&a.text.to_lowercase()),
                        Some("gone") => !contains(&now, &a.text),
                        Some("download" | "finish") => {
                            ["completed", "finished", "downloaded", "100%"]
                                .iter()
                                .any(|s| contains(&now, s))
                                && (a.text.is_empty() || contains(&now, &a.text))
                        }
                        Some("value") => c.is_some_and(|c| c.value.contains(&a.text)),
                        _ => contains(&now, &a.text),
                    };
                    if met {
                        break;
                    }
                    ensure!(std::time::Instant::now() < end, "expectation not met");
                    interruptible(200, io)?;
                }
            }
            _ => bail!("background_unavailable for {v}"),
        }
        Ok("ok".into())
    }
}

fn contains(scene: &Scene, text: &str) -> bool {
    let s = text.to_lowercase();
    scene
        .controls
        .iter()
        .any(|c| c.name.to_lowercase().contains(&s) || c.value.to_lowercase().contains(&s))
}

fn risky(a: &Action, c: Option<&Control>) -> bool {
    static RISK: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(r"(?i)\b(pay|order|purchase|buy|delete|erase|remove|reset|submit|send|transfer|password|allow|install|run|confirm|publish|close|sign in|log in|save changes|checkout|unsubscribe)\b").unwrap()
    });
    matches!(
        a.verb.as_str(),
        "close" | "type" | "set" | "drag" | "doubleclick" | "rightclick"
    ) || (a.verb == "press"
        && !matches!(
            a.text.as_str(),
            "ctrl+t" | "ctrl+l" | "tab" | "left" | "right" | "up" | "down" | "esc"
        ))
        || (a.verb == "click"
            && c.is_none_or(|c| c.password || c.name.is_empty() || RISK.is_match(&c.name)))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn address_bar_requires_specific_browser_label() {
        for (label, valid) in [
            ("Address and search bar", true),
            ("Omnibox", true),
            ("URL bar", true),
            ("Search bar", false),
            ("Email address", false),
            ("URL", false),
        ] {
            assert_eq!(
                address(&Control {
                    role: "edit".into(),
                    name: label.into(),
                    ..Default::default()
                }),
                valid
            );
        }
    }
    #[test]
    fn last_tab_guard() {
        let mut scene = Scene::default();
        scene.controls.push(Control {
            role: "tab".into(),
            selected: true,
            bounds: Rect(0, 0, 200, 50),
            ..Default::default()
        });
        scene.controls.push(Control {
            id: 3,
            role: "button".into(),
            name: "Close".into(),
            bounds: Rect(150, 5, 180, 45),
            ..Default::default()
        });
        assert_eq!(shortcut(&scene, "ctrl+w"), None);
        scene.controls.push(Control {
            role: "tab".into(),
            ..Default::default()
        });
        assert_eq!(shortcut(&scene, "ctrl+w"), Some(3));
    }
    #[test]
    fn payments_and_coordinates_require_consent() {
        let a = sightline_script::parse("click #2").unwrap().unwrap();
        assert!(risky(&a, None));
        assert!(risky(
            &a,
            Some(&Control {
                name: "Pay $45".into(),
                ..Default::default()
            })
        ));
    }
    #[test]
    fn window_normalized_coordinates() {
        let scene = Scene {
            bounds: Rect(-100, 100, 401, 401),
            ..Default::default()
        };
        assert_eq!(
            resolve(
                &scene,
                &Target {
                    point: Some((500., 500.)),
                    ..Default::default()
                }
            )
            .unwrap()
            .1,
            (150, 250)
        );
    }
}
