use super::*;
use std::{fs, io::Write};
use windows::Win32::UI::WindowsAndMessaging::{
    GWL_EXSTYLE, GetWindowLongW, WS_EX_NOACTIVATE, WS_EX_TRANSPARENT,
};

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
    let bar = Bar::new()?;
    let card = Card::new()?;
    let pop = Popover::new()?;
    bar.set_busy(true);
    bar.set_status("Thinking · Shift+Esc".into());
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
    card.show()?;
    pop.show()?;
    style(card.window(), 14., true);
    style(pop.window(), 12., true);
    let timer = slint::Timer::default();
    timer.start(
        slint::TimerMode::SingleShot,
        Duration::from_millis(700),
        move || {
            let result = (|| -> Result<()> {
                let hwnd = HWND(handle(card.window()) as _);
                chat_style(hwnd.0 as isize)?;
                let ex = unsafe { GetWindowLongW(hwnd, GWL_EXSTYLE) } as u32;
                ensure!(
                    ex & WS_EX_NOACTIVATE.0 != 0 && ex & WS_EX_TRANSPARENT.0 == 0,
                    "card must be interactive, handle={hwnd:?} styles={ex:x}"
                );
                snapshot(&dir, bar.window(), "bar")?;
                snapshot(&dir, card.window(), "card")?;
                snapshot(&dir, pop.window(), "pop")?;
                Ok(())
            })();
            if let Err(e) = result {
                let _ = fs::write(dir.join("error.log"), e.to_string());
            }
            let _ = slint::quit_event_loop();
        },
    );
    slint::run_event_loop_until_quit()?;
    Ok(())
}
