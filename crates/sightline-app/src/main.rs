#![windows_subsystem = "windows"]
mod catalog;
mod menu;
mod telemetry;
mod ui_test;
mod worker;
use anyhow::{Context, Result, ensure};
use raw_window_handle::{HasWindowHandle, RawWindowHandle};
use serde_json::{Value, json};
use sightline_agent::history::{Chat, Stats};
use sightline_app::*;
use sightline_secrets::{Settings, atomic_write};
use sightline_types::Rect;
use sightline_win::shell::{Event, Instance, Shell, frameless_window_style};
use slint::winit_030::{EventResult, WinitWindowAccessor, winit::event::WindowEvent};
use slint::{ComponentHandle, PhysicalPosition, Window};
use std::{
    path::{Path, PathBuf},
    sync::{Arc, atomic::Ordering, mpsc},
    time::{Duration, Instant},
};
use windows::Win32::{
    Foundation::{HWND, POINT},
    Graphics::Gdi::*,
    System::{ProcessStatus::EmptyWorkingSet, Threading::GetCurrentProcess},
};
use worker::{Bridge, Update, Work};

fn profile(root: &Path) -> Result<Value> {
    let path = root.join("window.json");
    if !path.try_exists()? {
        return Ok(json!({}));
    }
    let v: Value = serde_json::from_slice(&std::fs::read(path)?)?;
    ensure!(v.is_object(), "invalid window.json");
    Ok(v)
}
fn handle(window: &Window) -> isize {
    let wrapper = window.window_handle();
    if let Ok(raw) = wrapper.window_handle()
        && let RawWindowHandle::Win32(h) = raw.as_raw()
    {
        return h.hwnd.get();
    }
    0
}
fn screen(x: i32, y: i32) -> Rect {
    unsafe {
        let monitor = MonitorFromPoint(POINT { x, y }, MONITOR_DEFAULTTONEAREST);
        let mut info = MONITORINFO {
            cbSize: size_of::<MONITORINFO>() as u32,
            ..Default::default()
        };
        let _ = GetMonitorInfoW(monitor, &mut info);
        let r = info.rcWork;
        Rect(r.left, r.top, r.right, r.bottom)
    }
}
fn style(window: &Window, r: f32, quiet: bool) {
    let h = handle(window);
    if h == 0 {
        return;
    }
    if frameless_window_style(h, quiet).is_err() {
        return;
    }
    unsafe {
        let mut rect = windows::Win32::Foundation::RECT::default();
        if windows::Win32::UI::WindowsAndMessaging::GetClientRect(HWND(h as _), &mut rect).is_err()
        {
            return;
        }
        let diameter = if r == 0. {
            rect.bottom
        } else {
            (2. * r * window.scale_factor()).round() as i32
        };
        let region = CreateRoundRectRgn(0, 0, rect.right + 1, rect.bottom + 1, diameter, diameter);
        if SetWindowRgn(HWND(h as _), Some(region), true) == 0 {
            let _ = DeleteObject(region.into());
        }
    }
}
// Winit creates native windows lazily. Mirror this check in the isolated UI test.
fn maintain_frames(bar: &Bar, card: &Card, pop: &Popover) -> Result<()> {
    for (window, radius, quiet) in [
        (bar.window(), 0., bar.get_busy()),
        (card.window(), 14., true),
        (pop.window(), 12., true),
    ] {
        if window.is_visible() {
            let id = handle(window);
            if id != 0 && frameless_window_style(id, quiet)? {
                style(window, radius, quiet);
            }
        }
    }
    Ok(())
}

enum Pending {
    Step(mpsc::Sender<bool>),
    Install(sightline_updater::Update),
    Delete,
    Reset,
}
enum Input {
    Action(String),
    Submit(String),
    Choose(usize),
    Hover(i32, bool),
    Toggle(i32),
    Move(f32, f32),
    Resize(f32),
}
struct App {
    bar: Bar,
    card: Card,
    pop: Popover,
    root: PathBuf,
    settings: Settings,
    win: Value,
    bridge: Bridge,
    hover: telemetry::Hover,
    page: String,
    rows: Vec<Row>,
    chat: Chat,
    history: Vec<Chat>,
    models: Vec<sightline_net::Model>,
    stt_provider: String,
    transcribers: Vec<(String, String)>,
    voices: Vec<(String, String, String)>,
    discovery: u64,
    pending: Option<Pending>,
    editing: Option<String>,
    visible: bool,
    opened: bool,
    geometry: (u32, u32, u32),
    save_at: Option<Instant>,
}
impl App {
    fn send(&self, w: Work) {
        let _ = self.bridge.send.send(w);
    }
    fn persist(&self) -> Result<()> {
        atomic_write(
            &self.root.join("window.json"),
            &serde_json::to_vec_pretty(&self.win)?,
        )
    }
    fn changed(&self) -> Result<()> {
        self.persist()?;
        self.send(Work::Reset(self.chat.clone()));
        Ok(())
    }
    fn set(&mut self, k: &str, v: &str) -> Result<()> {
        self.settings.save(k, Some(v))?;
        self.changed()
    }
    fn edit(&mut self, key: &str) {
        self.bar.set_secret(sightline_secrets::is_secret_key(key));
        self.editing = Some(key.into());
        self.bar.set_prompt(match key {
            "model" => menu::choice(&self.win)
                .split_once(':')
                .map_or("", |(_, id)| id)
                .into(),
            "instructions" => std::fs::read_to_string(self.root.join("custom_instructions.txt"))
                .or_else(|_| std::fs::read_to_string(self.root.join("custom_prompt.txt")))
                .unwrap_or_default()
                .into(),
            _ if self.bar.get_secret() => "".into(),
            _ => self.settings.get(key).unwrap_or_default().into(),
        });
        self.card
            .set_heading(format!("Edit {key} · Enter to save").into());
        self.align();
        self.bar.invoke_edit();
    }
    fn reset(&mut self) {
        self.card.set_transcript(
            self.chat
                .said
                .iter()
                .map(|(role, text)| format!("{role}   {text}"))
                .collect::<Vec<_>>()
                .join("\n\n")
                .into(),
        );
        self.stats();
        self.send(Work::Reset(self.chat.clone()));
    }
    fn home(&mut self) {
        let p = top_center(self.bar.window());
        self.place(p.x, p.y);
        self.win["place"] = Value::Null;
    }
    fn place(&mut self, x: i32, y: i32) {
        self.bar.window().set_position(PhysicalPosition::new(x, y));
        self.win["place"] = json!([x, y]);
        self.save_at = Some(Instant::now() + Duration::from_millis(400));
        if self.opened {
            self.align();
        }
    }
    fn align(&self) {
        let bar = self.bar.window();
        let pos = bar.position();
        let scale = bar.scale_factor();
        let area = screen(pos.x, pos.y);
        let w = (self.card.get_wide() * scale) as i32;
        let gap = (8. * scale).round() as i32;
        let y = pos.y + bar.size().height as i32 + gap;
        let available = (area.3 - y).max(pos.y - gap - area.1).max(1);
        let desired = if self.page == "Chat" {
            410.
        } else {
            menu::card_height(
                self.rows.len(),
                self.card.get_heading() == "Settings",
                self.card.get_stats(),
            )
        };
        let h = (desired * scale).round() as i32;
        let h = h.min(available);
        self.card.set_tall(h as f32 / scale);
        let x = (pos.x + (bar.size().width as i32 - w) / 2)
            .max(area.0)
            .min((area.2 - w).max(area.0));
        self.card.window().set_position(PhysicalPosition::new(
            x,
            if y + h > area.3 {
                (pos.y - h - gap).max(area.1)
            } else {
                y
            },
        ));
        self.reposition_popup();
    }
    fn show_card(&mut self) {
        self.opened = true;
        if self.visible {
            self.align();
            let _ = self.card.show();
            style(self.card.window(), 14., true);
        }
    }
    fn hide_card(&mut self) {
        self.dismiss();
        let _ = self.card.hide();
        self.opened = false;
        if self.editing.take().is_some() {
            self.bar.set_prompt("".into());
            self.bar.set_secret(false);
        }
    }
    fn busy(&self, status: &str) {
        self.bar.set_status(status.into());
        self.bar.set_busy(!status.is_empty());
        if status.is_empty() {
            self.bar.set_mic(false);
        }
    }
    fn line(&mut self, role: &str, text: &str) {
        let label = match role {
            "step" => "+",
            "bad" => "×",
            "you" => "You",
            _ => "Sightline",
        };
        let prev = self.card.get_transcript();
        let log = format!(
            "{}{}{label}   {text}",
            prev,
            if prev.is_empty() { "" } else { "\n\n" }
        );
        self.card.invoke_append(log.into());
    }
    fn ask(&mut self, text: &str, p: Pending) {
        self.pending = Some(p);
        self.card
            .set_confirmation(self.settings.redact(text).into());
        self.menu("Chat");
    }
    fn respond(&mut self, allow: bool) -> Result<()> {
        self.card.set_confirmation("".into());
        match self.pending.take() {
            Some(Pending::Step(tx)) => {
                let _ = tx.send(allow);
            }
            Some(Pending::Install(u)) if allow => {
                self.card.set_progress(0.);
                self.send(Work::Install(u));
            }
            Some(Pending::Delete) if allow => self.send(Work::Delete),
            Some(Pending::Reset) if allow => {
                atomic_write(&self.root.join("custom_instructions.txt"), b"")?
            }
            _ => {}
        }
        Ok(())
    }
    fn action(&mut self, event: &str) -> Result<()> {
        match event {
            "exit" => {
                self.persist()?;
                self.bridge.stop.store(true, Ordering::Release);
                slint::quit_event_loop()?;
            }
            "toggle" if self.visible => self.action("hide")?,
            "show" | "toggle" => {
                self.visible = true;
                self.bar.show()?;
                style(self.bar.window(), 0., self.bar.get_busy());
                if self.opened {
                    self.show_card();
                }
            }
            "hide" => {
                self.dismiss();
                self.visible = false;
                self.card.hide()?;
                self.bar.hide()?;
            }
            "allow" | "deny" => self.respond(event == "allow")?,
            "dismiss" => self.dismiss(),
            "escape" if self.popup_visible() => self.dismiss(),
            "reveal" => self.menu("Chat"),
            "settings" if self.pending.is_some() => self.menu("Chat"),
            "settings" if self.opened && self.page != "Chat" => self.hide_card(),
            "settings" => self.menu("Settings"),
            "chat" => {
                if self.opened && self.page == "Chat" {
                    self.hide_card()
                } else {
                    self.menu("Chat")
                }
            }
            "back" | "escape" if self.editing.is_some() => {
                self.editing = None;
                self.bar.set_prompt("".into());
                self.bar.set_secret(false);
                self.menu("Settings");
            }
            "escape" | "stop" if self.bar.get_busy() => {
                self.bridge.stop.store(true, Ordering::Release);
                self.respond(false)?;
                self.busy("Stopping…");
            }
            "back" | "escape" if self.page == "Thinking effort" => self.menu("Model"),
            "back" | "escape" if self.page == "Transcription Model" => self.menu("Transcription"),
            "back" | "escape"
                if matches!(
                    self.page.as_str(),
                    "API keys"
                        | "Chat memory"
                        | "Local models"
                        | "Mouse cursor"
                        | "Instruction prompt"
                ) =>
            {
                self.menu("Advanced & API settings")
            }
            "back" | "escape" => {
                if matches!(self.page.as_str(), "Chat" | "Settings") {
                    self.hide_card()
                } else {
                    self.menu("Settings")
                }
            }
            "new" if !self.bar.get_busy() => {
                self.chat = Chat::default();
                self.reset();
                self.menu("Chat");
            }
            "speaker" => {
                let value = !self.bar.get_speaker();
                self.bar.set_speaker(value);
                self.win["speaker"] = json!(value);
                self.persist()?;
                if self.page == "Settings" {
                    self.menu("Settings");
                }
            }
            "mic" if self.bar.get_mic() => self.action("stop")?,
            "mic" if !self.bar.get_busy() => {
                self.bridge.stop.store(false, Ordering::Release);
                self.bar.set_mic(true);
                self.busy("Starting mic");
                self.send(Work::Listen);
            }
            _ => {}
        }
        Ok(())
    }
    fn submit(&mut self, text: String) -> Result<()> {
        self.bar.set_prompt("".into());
        self.bar.set_secret(false);
        if let Some(k) = self.editing.take() {
            match k.as_str() {
                "instructions" => {
                    atomic_write(&self.root.join("custom_instructions.txt"), text.as_bytes())?;
                    self.changed()?;
                }
                "model" => {
                    let p = menu::choice(&self.win)
                        .split(':')
                        .next()
                        .unwrap_or_default();
                    self.win["brain"] = json!({"model":format!("{p}:{}",text.trim())});
                    self.changed()?;
                }
                "SIGHTLINE_MEMORY" => {
                    ensure!(
                        (8000..=2000000).contains(&text.trim().parse::<u32>()?),
                        "choose 8000 to 2000000 tokens"
                    );
                    self.set(&k, &text)?;
                }
                _ => self.set(&k, &text)?,
            }
            match self.page.as_str() {
                "Transcription" => self.open_transcribers(),
                "Provider" => self.open_models(),
                "Voice" => self.open_voices(),
                _ => self.menu("Settings"),
            }
        } else if !text.trim().is_empty() && !self.bar.get_busy() {
            self.bridge.stop.store(false, Ordering::Release);
            if (self.page != "Chat" || !self.opened) && self.win["subtitles"] != false {
                self.menu("Chat");
            }
            self.busy("Thinking · Shift+Esc");
            self.line("you", &self.settings.redact(&text));
            self.send(Work::Task(text));
        }
        Ok(())
    }
    fn update(&mut self, u: Update) -> Result<()> {
        match u {
            Update::State(s) => self.busy(&s),
            Update::Line(role, s) => {
                if (!self.opened || self.page != "Chat")
                    && (self.win["subtitles"] != false || role == "bad")
                {
                    self.menu("Chat");
                }
                self.line(&role, &s);
            }
            Update::Stats(s) => {
                self.chat.stats = s;
                self.stats();
            }
            Update::Ask(s, tx) => self.ask(&s, Pending::Step(tx)),
            Update::Finished(c) => {
                self.busy("");
                self.chat = c;
                self.stats();
                if (self.bar.get_speaker() || self.win["screen_reader"] == true)
                    && let Some(t) = self.chat.turns.last()
                    && t.status == "done"
                    && !t.answer.is_empty()
                {
                    self.send(Work::Speak(t.answer.clone()));
                }
            }
            Update::Voice(s) => {
                self.busy("");
                if !self.bridge.stop.load(Ordering::Acquire) {
                    self.submit(s)?;
                }
            }
            Update::Error(s) => {
                self.busy("");
                self.card.set_progress(-1.);
                self.menu("Chat");
                self.line("bad", &s);
            }
            Update::NewVersion(u) => self.ask(
                &format!("Download and install {}?", u.tag),
                Pending::Install(u),
            ),
            Update::Progress(n) => self.card.set_progress(n),
            Update::Catalog(generation, list)
                if generation == self.discovery && self.opened && self.editing.is_none() =>
            {
                self.apply_catalog(list);
            }
            Update::Catalog(..) => {}
            Update::Exit => self.action("exit")?,
        }
        Ok(())
    }
    fn input(&mut self, e: Input) -> Result<()> {
        match e {
            Input::Action(s) => self.action(&s)?,
            Input::Submit(s) => self.submit(s)?,
            Input::Choose(i) => self.choose(i)?,
            Input::Toggle(i) => self.toggle(i),
            Input::Hover(i, h) => self.hover(i, h),
            Input::Move(dx, dy) => {
                let p = self.bar.window().position();
                let u = self.bar.window().scale_factor();
                self.place(p.x + (dx * u) as i32, p.y + (dy * u) as i32);
            }
            Input::Resize(dx) => {
                let width = (self.card.get_wide() + 2. * dx).clamp(330., 680.);
                self.card.set_wide(width);
                self.win["card_wide"] = json!(width.round() as i32);
                self.save_at = Some(Instant::now() + Duration::from_millis(400));
                self.align();
            }
        }
        Ok(())
    }
    fn tick(&mut self, shell: &Shell, rx: &mpsc::Receiver<Input>) -> Result<()> {
        for e in shell.events.try_iter() {
            match e {
                Event::Show => self.action("show")?,
                Event::Toggle => self.action("toggle")?,
                Event::Quit => self.action("exit")?,
                Event::Settings => {
                    self.action("show")?;
                    self.menu("Settings");
                }
                Event::NewChat => {
                    self.action("show")?;
                    self.action("new")?;
                }
                Event::Mic => self.action("mic")?,
                Event::Stop => self.action("stop")?,
                Event::Prompt => {
                    self.action("show")?;
                    self.bar.invoke_edit();
                }
            }
        }
        // Motion coordinates are relative to the last presented window. Only
        // apply the latest delta from each batch, never sum stale offsets.
        let mut motion = None;
        for e in rx.try_iter() {
            match e {
                Input::Move(..) | Input::Resize(_) => motion = Some(e),
                _ => self.input(e)?,
            }
        }
        if let Some(e) = motion {
            self.input(e)?;
        }
        while let Ok(u) = self.bridge.updates.try_recv() {
            self.update(u)?;
        }
        if self.save_at.is_some_and(|at| Instant::now() >= at) {
            self.save_at = None;
            self.persist()?;
        }
        self.check_popup();
        maintain_frames(&self.bar, &self.card, &self.pop)?;
        let dims = (
            self.bar.window().size().height,
            self.card.window().size().width,
            self.card.window().size().height,
        );
        if self.geometry != dims {
            self.geometry = dims;
            style(self.bar.window(), 0., self.bar.get_busy());
            if self.opened {
                self.align();
                style(self.card.window(), 14., true);
            }
        }
        Ok(())
    }
}

fn top_center(window: &Window) -> PhysicalPosition {
    let work = screen(0, 0);
    PhysicalPosition::new(
        work.0 + (work.width() - window.size().width as i32) / 2,
        work.1 + 12,
    )
}

fn position(bar: &Bar, win: &Value) {
    let pos = match (win["place"][0].as_i64(), win["place"][1].as_i64()) {
        (Some(x), Some(y)) => PhysicalPosition::new(x as i32, y as i32),
        _ => top_center(bar.window()),
    };
    bar.window().set_position(pos);
    bar.set_speaker(win["speaker"].as_bool().unwrap_or(true));
}

fn hide_on_close(window: &Window, sender: &mpsc::Sender<Input>) {
    let tx = sender.clone();
    window.on_close_requested(move || {
        let _ = tx.send(Input::Action("hide".into()));
        slint::CloseRequestResponse::KeepWindowShown
    });
}

macro_rules! listen {
    ($tx:ident, $widget:ident, $method:ident, |$($arg:ident),*| $event:expr) => {{
        let sender = $tx.clone();
        $widget.$method(move |$($arg),*| { let _ = sender.send($event); });
    }}
}

fn finish_startup(
    bar: Bar,
    root: PathBuf,
    settings: Settings,
    mut win: Value,
    tx: &mpsc::Sender<Input>,
) -> Result<App> {
    let card = Card::new()?;
    let pop = Popover::new()?;
    if win["brain"].is_null()
        && let Some(spec) = settings.get("SIGHTLINE_MODEL")
    {
        win["brain"] = json!({"model":spec});
    }
    card.set_wide(win["card_wide"].as_f64().unwrap_or(330.).clamp(330., 680.) as f32);
    listen!(tx, card, on_action, |s| Input::Action(s.into()));
    listen!(tx, card, on_choose, |i| Input::Choose(i as usize));
    listen!(tx, card, on_resize_by, |x| Input::Resize(x));
    listen!(tx, card, on_hover, |i, h| Input::Hover(i, h));
    listen!(tx, card, on_toggle, |i| Input::Toggle(i));
    hide_on_close(card.window(), tx);
    hide_on_close(pop.window(), tx);
    let app = App {
        bar,
        card,
        pop,
        bridge: worker::start(root.clone()),
        root,
        win,
        settings,
        hover: Default::default(),
        page: String::new(),
        rows: vec![],
        models: vec![],
        stt_provider: String::new(),
        transcribers: vec![],
        voices: vec![],
        discovery: 0,
        chat: Chat::default(),
        history: vec![],
        pending: None,
        editing: None,
        visible: true,
        opened: false,
        geometry: (0, 0, 0),
        save_at: None,
    };
    app.stats();
    Ok(app)
}

// The software renderer has no RenderingNotifier. Propagate the first redraw
// to Slint (which renders and presents synchronously), then resume on the next turn.
fn after_first_frame(window: &Window, callback: impl FnOnce() + 'static) {
    let mut pending = Some(callback);
    window.on_winit_window_event(move |_, event| {
        if matches!(event, WindowEvent::RedrawRequested)
            && let Some(init) = pending.take()
        {
            slint::Timer::single_shot(Duration::ZERO, init);
        }
        EventResult::Propagate
    });
}

fn launch(root: PathBuf, started: Instant) -> Result<()> {
    let Some(instance) = Instance::acquire()? else {
        return Ok(());
    };
    // Only the saved position and speaker state affect the first frame.
    let saved = root.try_exists()?.then(|| profile(&root)).transpose()?;
    // The post-paint hook uses winit's RedrawRequested event.
    slint::BackendSelector::new()
        .backend_name("winit".into())
        .select()?;
    let backend = started.elapsed();
    let bar = Bar::new()?;
    let created = started.elapsed();
    let (tx, rx) = mpsc::channel();
    listen!(tx, bar, on_action, |s| Input::Action(s.into()));
    listen!(tx, bar, on_submit, |s| Input::Submit(s.into()));
    listen!(tx, bar, on_move_by, |x, y| Input::Move(x, y));
    hide_on_close(bar.window(), &tx);
    let (ready, loading) = mpsc::channel();
    let data = root.clone();
    let first_run = saved.is_none();
    bar.show()?;
    position(&bar, saved.as_ref().unwrap_or(&Value::Null));
    style(bar.window(), 0., false);
    let shown = started.elapsed();
    after_first_frame(bar.window(), move || {
        let painted = started.elapsed();
        // Migration may copy large legacy model and chat directories. Keep the
        // Slint loop responsive and queue bar input until the vault is ready.
        std::thread::spawn(move || {
            let load = || -> Result<_> {
                let shell = instance.start_shell()?;
                let settings = Settings::open(&data)?;
                let win = match saved {
                    Some(win) => win,
                    None => profile(&data)?,
                };
                Ok((shell, settings, win, painted))
            };
            let _ = ready.send(load());
        });
    });

    let mut running = None;
    let (failed, error) = mpsc::channel();
    let timer = slint::Timer::default();
    timer.start(
        slint::TimerMode::Repeated,
        Duration::from_millis(25),
        move || {
            if running.is_none() {
                let result = match loading.try_recv() {
                    Ok(result) => result,
                    Err(mpsc::TryRecvError::Empty) => return,
                    Err(e) => Err(e.into()),
                };
                let init = result.and_then(|(shell, settings, win, painted)| {
                    if first_run {
                        position(&bar, &win);
                    }
                    let app = finish_startup(bar.clone_strong(), root.clone(), settings, win, &tx)?;
                    if std::env::var_os("SIGHTLINE_STARTUP_TRACE").is_some() {
                        let timing = json!({
                            "backend_ms": backend.as_millis(),
                            "bar_created_ms": created.as_millis(),
                            "bar_shown_ms": shown.as_millis(),
                            "first_frame_ms": painted.as_millis(),
                            "ready_ms": started.elapsed().as_millis(),
                        });
                        std::fs::write(root.join("startup.json"), timing.to_string())?;
                    }
                    // Release cold startup pages once. No permanent working-set cap.
                    unsafe {
                        let _ = EmptyWorkingSet(GetCurrentProcess());
                    }
                    Ok((app, shell))
                });
                match init {
                    Ok(state) => running = Some(state),
                    Err(e) => {
                        let _ = failed.send(e);
                        let _ = slint::quit_event_loop();
                        return;
                    }
                }
            }
            if let Some((app, shell)) = &mut running
                && let Err(e) = app.tick(shell, &rx)
            {
                let msg = app.settings.redact(&e.to_string());
                app.line("bad", &msg);
                app.menu("Chat");
            }
        },
    );
    slint::run_event_loop_until_quit()?;
    if let Ok(err) = error.try_recv() {
        return Err(err);
    }
    Ok(())
}
fn main() -> Result<()> {
    let started = Instant::now();
    let mut args = std::env::args_os().skip(1);
    let flag = args.next();
    if flag.as_deref() == Some(std::ffi::OsStr::new("--ui-test")) {
        return ui_test::run(PathBuf::from(
            args.next().context("missing output directory")?,
        ));
    }
    if flag.as_deref() == Some(std::ffi::OsStr::new("--self-test")) {
        return self_test(&PathBuf::from(args.next().context("missing output path")?));
    }
    let root = sightline_secrets::data_dir()?;
    let result = launch(root.clone(), started);
    if let Err(e) = &result
        && let Ok(s) = Settings::open(&root)
    {
        sightline_agent::crash(&root, &s, &e.to_string());
    }
    result
}
