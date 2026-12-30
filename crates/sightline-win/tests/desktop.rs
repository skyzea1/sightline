//! Exercise the real system UIA provider with a live message pump, not a mock.
#![cfg(windows)]
use anyhow::{Context, Result};
use sightline_win::{Pattern, Reader, Window, capture};
use std::{sync::mpsc, thread, time::Duration};
use windows::{Win32::UI::WindowsAndMessaging::*, core::w};

#[test]
fn background_edit_roundtrip() -> Result<()> {
    let (tx, rx) = mpsc::channel();
    let host = thread::spawn(move || -> Result<()> {
        unsafe {
            let h = CreateWindowExW(
                WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
                w!("STATIC"),
                w!("Sightline test form"),
                WS_POPUP | WS_VISIBLE,
                30,
                100,
                440,
                120,
                None,
                None,
                None,
                None,
            )?;
            CreateWindowExW(
                WINDOW_EX_STYLE::default(),
                w!("EDIT"),
                w!("first"),
                WS_CHILD | WS_VISIBLE | WS_TABSTOP | WS_BORDER,
                10,
                20,
                240,
                36,
                Some(h),
                None,
                None,
                None,
            )?;
            CreateWindowExW(
                WINDOW_EX_STYLE::default(),
                w!("BUTTON"),
                w!("OK"),
                WS_CHILD | WS_VISIBLE,
                270,
                20,
                80,
                36,
                Some(h),
                None,
                None,
                None,
            )?;
            tx.send(h.0 as isize)?;
            let mut msg = MSG::default();
            while IsWindow(Some(h)).as_bool() && GetMessageW(&mut msg, None, 0, 0).0 > 0 {
                DispatchMessageW(&msg);
            }
            Ok(())
        }
    });
    let id = rx.recv_timeout(Duration::from_secs(5))?;
    let w = Window::from_id(id).context("missing test form")?;
    let reader = Reader::start()?;
    let scene = reader.scene(w)?;
    let field = scene
        .controls
        .iter()
        .find(|c| c.role == "edit")
        .context("no edit provider")?;
    reader
        .apply(w, field.id, Pattern::Value("verified".into()))?
        .context("no value pattern")?;
    assert_eq!(
        reader.apply(w, field.id, Pattern::Read)?.as_deref(),
        Some("verified")
    );
    sightline_win::input::post_type(w, "posted text", Some(field.bounds.center()))?;
    let mut posted = None;
    for _ in 0..30 {
        thread::sleep(Duration::from_millis(20));
        posted = reader.apply(w, field.id, Pattern::Read)?;
        if posted.as_deref() == Some("posted text") {
            break;
        }
    }
    assert_eq!(posted.as_deref(), Some("posted text"));
    let button = scene
        .controls
        .iter()
        .find(|c| c.role == "button")
        .context("no button")?;
    reader
        .apply(w, button.id, Pattern::Invoke)?
        .context("no invoke pattern")?;
    let image = capture(w)?;
    assert_eq!(
        image.rgb.len(),
        (image.bounds.width() * image.bounds.height() * 3) as usize
    );
    assert!(image.rgb.iter().any(|&b| b != 0));
    w.close()?;
    for _ in 0..100 {
        if host.is_finished() {
            break;
        }
        thread::sleep(Duration::from_millis(20));
    }
    assert!(host.is_finished(), "host did not process WM_CLOSE");
    host.join().unwrap()?;
    Ok(())
}
