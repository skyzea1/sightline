use super::*;
use std::{fs, io::Write};
use windows::Win32::{Foundation::RECT, UI::WindowsAndMessaging::*};

fn check_frame(win: &Window, name: &str, quiet: bool) -> Result<()> {
    let h = HWND(handle(win) as _);
    let mut outer = RECT::default();
    let mut client = RECT::default();
    unsafe {
        let flags = GetWindowLongW(h, GWL_STYLE) as u32;
        let ex = GetWindowLongW(h, GWL_EXSTYLE) as u32;
        ensure!(
            flags & (WS_CAPTION | WS_THICKFRAME).0 == 0 && flags & WS_POPUP.0 != 0,
            "{name} has a frame: {flags:x}"
        );
        ensure!(
            ex & WS_EX_TOOLWINDOW.0 != 0
                && ex & (WS_EX_APPWINDOW | WS_EX_TRANSPARENT).0 == 0
                && (ex & WS_EX_NOACTIVATE.0 != 0) == quiet,
            "{name} ex style {ex:x}"
        );
        GetWindowRect(h, &mut outer)?;
        GetClientRect(h, &mut client)?;
    }
    ensure!(
        outer.right - outer.left == client.right && outer.bottom - outer.top == client.bottom,
        "{name} non-client pixels: {outer:?} vs {client:?}"
    );
    Ok(())
}

fn check_pill(dir: &Path, win: &Window) -> Result<()> {
    let frame = sightline_win::print_window(handle(win))?;
    let width = frame.bounds.width() as usize;
    let height = frame.bounds.height() as usize;
    ensure!(
        width >= 290 && height >= 35,
        "pill dimensions {width}x{height}"
    );
    let mut file = fs::File::create(dir.join("native.rgba"))?;
    file.write_all(&(width as u32).to_le_bytes())?;
    file.write_all(&(height as u32).to_le_bytes())?;
    for pixel in frame.rgb.as_chunks::<3>().0.iter() {
        file.write_all(&[pixel[0], pixel[1], pixel[2], 255])?;
    }
    for (y, row) in frame.rgb.chunks_exact(3 * width).enumerate() {
        let dark = row
            .as_chunks::<3>()
            .0
            .iter()
            .filter(|p| p.iter().all(|c| c.abs_diff(0x58) <= 3))
            .count();
        ensure!(
            dark * 2 > width,
            "PrintWindow row {y}: {dark}/{width} pill pixels"
        );
    }
    unsafe {
        let rgn = CreateRectRgn(0, 0, 0, 0);
        let _ = GetWindowRgn(HWND(handle(win) as _), rgn);
        let round =
            !PtInRegion(rgn, 0, 0).as_bool() && PtInRegion(rgn, width as i32 / 2, 2).as_bool();
        let _ = DeleteObject(rgn.into());
        ensure!(round, "pill missing rounded region");
    }
    Ok(())
}

fn snapshot(dir: &Path, win: &Window, name: &str) -> Result<()> {
    let pixels = win.take_snapshot().map_err(|e| anyhow::anyhow!("{e}"))?;
    let mut file = fs::File::create(dir.join(format!("{name}.rgba")))?;
    file.write_all(&pixels.width().to_le_bytes())?;
    file.write_all(&pixels.height().to_le_bytes())?;
    file.write_all(pixels.as_bytes())?;
    Ok(())
}

// Only capture the three Slint components created in this empty test profile.
pub fn run(dir: PathBuf) -> Result<()> {
    fs::create_dir_all(&dir)?;
    let log = dir.join("error.log");
    std::panic::set_hook(Box::new(move |e| {
        let _ = fs::write(&log, e.to_string());
    }));
    fs::write(dir.join("error.log"), "UI initialization did not finish")?;
    let bar = Bar::new()?;
    let card = Card::new()?;
    let pop = Popover::new()?;
    card.set_heading("Sightline".into());
    card.set_chat(true);
    card.set_tall(290.);
    card.set_wide(390.);
    card.set_transcript("You   Find the project notes in my browser.\n\n+   Pinned the Notes tab.\n\nSightline   The notes are open in the background. You can keep working in your current window.".into());
    card.set_rate("2t 8s · 48 tok/s".into());
    card.set_tokens("12k tok · 96%".into());
    card.set_context("14%".into());
    card.set_selected(1);
    pop.set_title_text("Token usage".into());
    let items = [
        ("Cache hit", "96%"),
        ("Uncached input", "480"),
        ("Cached input", "11,520"),
        ("Output", "697"),
    ]
    .into_iter()
    .map(|(a, b)| Metric {
        label: a.into(),
        value: b.into(),
        tint: slint::Color::from_rgb_u8(212, 214, 220),
    })
    .collect::<Vec<_>>();
    pop.set_items(std::rc::Rc::new(slint::VecModel::from(items)).into());
    bar.show()?;
    style(bar.window(), 0., false);
    bar.window().set_position(PhysicalPosition::new(50, 50));
    card.window().set_position(PhysicalPosition::new(50, 120));
    pop.window().set_position(PhysicalPosition::new(50, 450));
    card.show()?;
    pop.show()?;
    style(card.window(), 14., true);
    style(pop.window(), 12., true);
    let frames = slint::Timer::default();
    let (b, c, p) = (bar.clone_strong(), card.clone_strong(), pop.clone_strong());
    let errors = dir.clone();
    frames.start(
        slint::TimerMode::Repeated,
        Duration::from_millis(25),
        move || {
            if let Err(e) = maintain_frames(&b, &c, &p) {
                let _ = fs::write(errors.join("error.log"), e.to_string());
            }
        },
    );
    let timer = slint::Timer::default();
    timer.start(
        slint::TimerMode::SingleShot,
        Duration::from_millis(700),
        move || {
            let result = (|| -> Result<()> {
                check_frame(bar.window(), "bar", false)?;
                check_frame(card.window(), "card", true)?;
                check_frame(pop.window(), "popover", true)?;
                fs::write(dir.join("error.log"), "native capture did not finish")?;
                check_pill(&dir, bar.window())?;
                fs::write(dir.join("error.log"), "snapshot did not finish")?;
                snapshot(&dir, bar.window(), "bar")?;
                snapshot(&dir, card.window(), "card")?;
                snapshot(&dir, pop.window(), "pop")?;
                fs::write(dir.join("error.log"), "settings initialization did not finish")?;
                let (tx, _rx) = mpsc::channel();
                let profile = dir.join("profile");
                fs::create_dir_all(&profile)?;
                let settings = Settings::open(&profile)?;
                let win = json!({"brain":{"model":"fireworks:accounts/fireworks/routers/my-router"},
                    "ears":{"model":"assemblyai:universal-3-6-pro"},"voice":"aai:aai-carrie"});
                let mut app = finish_startup(bar.clone_strong(), profile, settings, win, &tx)?;
                app.menu("Settings");
                ensure!(app.rows.len() == 17 && app.rows[16].label == "Close Sightline", "incomplete settings");
                ensure!(app.rows[1].detail == "my-router" && app.rows[4].detail == "Carrie", "raw identifiers");
                ensure!(app.rows.iter().all(|r| r.info.contains(":\n")), "missing settings help");
                check_settings(dir.clone(), app, false);
                Ok(())
            })();
            if let Err(e) = result {
                let _ = fs::write(dir.join("error.log"), e.to_string());
                let _ = slint::quit_event_loop();
            }
        },
    );
    slint::run_event_loop_until_quit()?;
    Ok(())
}

fn check_settings(dir: PathBuf, mut app: App, wide: bool) {
    let width = if wide { 680. } else { 330. };
    app.card.set_wide(width);
    app.card.set_tall(menu::card_height(17, true, true));
    slint::Timer::single_shot(Duration::from_millis(300), move || {
        let result = (|| -> Result<()> {
            maintain_frames(&app.bar, &app.card, &app.pop)?;
            check_frame(app.card.window(), "settings", true)?;
            snapshot(&dir, app.card.window(), if wide { "wide" } else { "settings" })?;
            ensure!(app.card.get_body_height() >= 544., "settings clipped: {}", app.card.get_body_height());
            ensure!((app.card.get_detail_limit() - (width - 18.) * 0.48).abs() < 1., "detail width: {}", app.card.get_detail_limit());
            if !wide {
                check_settings(dir.clone(), app, true);
                return Ok(());
            }
            app.menu("Advanced & API settings");
            ensure!(app.rows.iter().all(|r| r.info.contains(":\n")), "missing advanced help");
            fs::remove_file(dir.join("error.log"))?;
            let _ = slint::quit_event_loop();
            Ok(())
        })();
        if let Err(e) = result {
            let _ = fs::write(dir.join("error.log"), e.to_string());
            let _ = slint::quit_event_loop();
        }
    });
}
