//! Targeted, client-coordinate messages only. Wheel messages use screen coordinates.
use super::*;
use anyhow::bail;
use std::{thread::sleep, time::Duration};
use windows::Win32::Graphics::Gdi::ScreenToClient;

fn pack((x, y): Point) -> isize {
    ((x as u16 as u32) | ((y as u16 as u32) << 16)) as isize
}
fn client(h: HWND, (x, y): Point) -> Result<Point> {
    let mut p = POINT { x, y };
    unsafe {
        ScreenToClient(h, &mut p).ok()?;
    }
    Ok((p.x, p.y))
}
fn child(w: Window, p: Point) -> Result<HWND> {
    let mut h = w.check()?;
    let r = w.bounds()?;
    ensure!(
        (r.0..r.2).contains(&p.0) && (r.1..r.3).contains(&p.1),
        "outside pinned window"
    );
    for _ in 0..32 {
        let (x, y) = client(h, p)?;
        let sub = unsafe {
            ChildWindowFromPointEx(h, POINT { x, y }, CWP_SKIPINVISIBLE | CWP_SKIPTRANSPARENT)
        };
        if sub.0.is_null() || sub == h {
            break;
        }
        h = sub;
    }
    Ok(h)
}

fn focused(w: Window) -> Result<HWND> {
    let h = w.check()?;
    let mut info = GUITHREADINFO {
        cbSize: size_of::<GUITHREADINFO>() as u32,
        ..Default::default()
    };
    unsafe {
        if GetGUIThreadInfo(GetWindowThreadProcessId(h, None), &mut info).is_ok()
            && IsChild(h, info.hwndFocus).as_bool()
        {
            return Ok(info.hwndFocus);
        }
    }
    Ok(h)
}
fn post(h: HWND, msg: u32, wp: usize, lp: isize) -> Result<()> {
    ensure!(!h.0.is_null(), "missing target");
    unsafe {
        PostMessageW(Some(h), msg, WPARAM(wp), LPARAM(lp))?;
    }
    Ok(())
}
pub fn post_hover(w: Window, p: Point) -> Result<()> {
    let h = child(w, p)?;
    post(h, WM_MOUSEMOVE, 0, pack(client(h, p)?))
}

#[derive(Clone, Copy)]
pub enum Button {
    Left,
    Right,
    Middle,
}

pub fn post_click(w: Window, p: Point, button: Button, count: u8) -> Result<()> {
    let h = child(w, p)?;
    let lp = pack(client(h, p)?);
    let (down, up, dbl, mask) = match button {
        Button::Left => (WM_LBUTTONDOWN, WM_LBUTTONUP, WM_LBUTTONDBLCLK, 1),
        Button::Right => (WM_RBUTTONDOWN, WM_RBUTTONUP, WM_RBUTTONDBLCLK, 2),
        Button::Middle => (WM_MBUTTONDOWN, WM_MBUTTONUP, WM_MBUTTONDBLCLK, 16),
    };
    post(h, WM_MOUSEMOVE, 0, lp)?;
    sleep(Duration::from_millis(25));
    ensure!(child(w, p)? == h, "target changed");
    post(h, down, mask, lp)?;
    post(h, up, 0, lp)?;
    if count > 1 {
        post(h, dbl, mask, lp)?;
        post(h, up, 0, lp)?;
    }
    Ok(())
}

pub fn post_scroll(w: Window, p: Point, dx: i32, dy: i32) -> Result<()> {
    let h = child(w, p)?;
    for (msg, d) in [(WM_MOUSEWHEEL, dy), (WM_MOUSEHWHEEL, dx)] {
        if d != 0 {
            post(
                h,
                msg,
                pack((0, d.clamp(-273, 273) * 120)) as usize,
                pack(p),
            )?;
        }
    }
    Ok(())
}
pub fn post_scroll_edge(w: Window, p: Point, bottom: bool) -> Result<()> {
    let h = child(w, p)?;
    post(h, WM_VSCROLL, if bottom { 7 } else { 6 }, 0)?;
    post_scroll(w, p, 0, if bottom { -24 } else { 24 })?;
    vk(h, if bottom { 0x23 } else { 0x24 })
}

pub fn post_drag(w: Window, start: Point, via: &[Point]) -> Result<()> {
    let h = child(w, start)?;
    let mut prev = client(h, start)?;
    post(h, WM_MOUSEMOVE, 0, pack(prev))?;
    sleep(Duration::from_millis(20));
    post(h, WM_LBUTTONDOWN, 1, pack(prev))?;
    let mut last = prev;
    let moved = (|| -> Result<()> {
        for &dest in via {
            let end = client(h, dest)?;
            for i in 1..=8 {
                w.check()?;
                let step = |a: i32, b: i32| ((a as i64 * (8 - i) + b as i64 * i) / 8) as i32;
                last = (step(prev.0, end.0), step(prev.1, end.1));
                post(h, WM_MOUSEMOVE, 1, pack(last))?;
                sleep(Duration::from_millis(12));
            }
            prev = end;
        }
        Ok(())
    })();
    let released = post(h, WM_LBUTTONUP, 0, pack(last));
    moved.and(released)
}

fn vk(h: HWND, key: usize) -> Result<()> {
    post(h, WM_KEYDOWN, key, 1)?;
    post(h, WM_KEYUP, key, 0xc0000001)
}
pub fn post_key(w: Window, combo: &str) -> Result<()> {
    let h = focused(w)?;
    let key = match combo.to_ascii_lowercase().as_str() {
        "esc" | "escape" => 27,
        "enter" | "return" => 13,
        "tab" => 9,
        "space" => 32,
        "left" => 37,
        "up" => 38,
        "right" => 39,
        "down" => 40,
        "home" => 36,
        "end" => 35,
        "delete" | "del" => 46,
        "backspace" => 8,
        "pageup" => 33,
        "pagedown" => 34,
        "ctrl+a" => return post(h, 0xb1, 0, -1),
        "alt+left" => return post(h, WM_APPCOMMAND, h.0 as usize, 1 << 16),
        "alt+right" => return post(h, WM_APPCOMMAND, h.0 as usize, 2 << 16),
        _ => bail!("background_key_chord_unavailable"),
    };
    vk(h, key)
}
pub fn post_type(w: Window, text: &str, p: Option<Point>) -> Result<()> {
    let h = if let Some(xy) = p {
        post_click(w, xy, Button::Left, 1)?;
        let h = child(w, xy)?;
        post(h, 0xb1, 0, -1)?;
        h
    } else {
        focused(w)?
    };
    for c in text.chars() {
        match c {
            '\n' => vk(h, 13)?,
            '\t' => vk(h, 9)?,
            _ => post(
                h,
                if c as u32 > 65535 {
                    WM_UNICHAR
                } else {
                    WM_CHAR
                },
                c as usize,
                1,
            )?,
        }
    }
    Ok(())
}

#[test]
fn negative_monitor_and_wheel_delta() {
    assert_eq!(pack((-1, -2)), 0xfffeffff);
    assert_eq!(pack((0, -120)), 0xff880000);
}
