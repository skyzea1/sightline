//! Explicit opt-in pointer modes. Default and unknown modes cannot enter
//! the physical dispatch path, even when background posting fails.
use super::*;
use crate::input::{Button, post_click};
use std::{thread::sleep, time::Duration};
use windows::Win32::{System::SystemInformation::GetTickCount, UI::Input::KeyboardAndMouse::*};

#[derive(Default, Clone, Copy, Debug, PartialEq, Eq)]
pub enum Mode {
    #[default]
    Dual,
    Keep,
    Snap,
    Glide,
}
impl Mode {
    pub fn parse(value: Option<&str>) -> Self {
        match value {
            Some("keep") => Self::Keep,
            Some("snap") => Self::Snap,
            Some("glide") => Self::Glide,
            _ => Self::Dual,
        }
    }
    pub fn background(self) -> bool {
        matches!(self, Self::Dual | Self::Keep)
    }
    pub fn click(
        self,
        w: Window,
        p: Point,
        button: Button,
        count: u8,
        stopped: impl Fn() -> bool,
    ) -> Result<()> {
        if self.background() {
            let posted = post_click(w, p, button, count);
            if self == Self::Dual || posted.is_ok() {
                return posted;
            }
        }
        w.check()?;
        ensure!(
            Window::foreground() == Some(w) && w.uncovered(p),
            "background_unavailable"
        );
        let mut prev = POINT::default();
        unsafe {
            let mut activity = LASTINPUTINFO {
                cbSize: size_of::<LASTINPUTINFO>() as u32,
                dwTime: 0,
            };
            GetLastInputInfo(&mut activity).ok()?;
            ensure!(
                GetTickCount().wrapping_sub(activity.dwTime) > 600,
                "mouse or keyboard in use"
            );
            GetCursorPos(&mut prev)?;
        }
        let origin = prev;
        let steps = if self == Self::Glide { 14 } else { 1 };
        for i in 1..=steps {
            let mut now = POINT::default();
            unsafe {
                GetCursorPos(&mut now)?;
            }
            ensure!(
                !stopped() && now == prev && Window::foreground() == Some(w) && w.uncovered(p),
                "pointer action interrupted"
            );
            prev.x = origin.x + (p.0 - origin.x) * i / steps;
            prev.y = origin.y + (p.1 - origin.y) * i / steps;
            unsafe {
                SetCursorPos(prev.x, prev.y)?;
            }
            if steps > 1 {
                sleep(Duration::from_millis(10));
            }
        }
        let (down, up) = match button {
            Button::Left => (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
            Button::Right => (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
            Button::Middle => (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
        };
        let event = |flags| INPUT {
            r#type: INPUT_MOUSE,
            Anonymous: INPUT_0 {
                mi: MOUSEINPUT {
                    dwFlags: flags,
                    ..Default::default()
                },
            },
        };
        let mut now = POINT::default();
        unsafe {
            GetCursorPos(&mut now)?;
            let sent =
                if !stopped() && now == prev && Window::foreground() == Some(w) && w.uncovered(p) {
                    let events = [event(down), event(up), event(down), event(up)];
                    SendInput(
                        &events[..usize::from(count.clamp(1, 2)) * 2],
                        size_of::<INPUT>() as i32,
                    )
                } else {
                    0
                };
            GetCursorPos(&mut now)?;
            if self != Self::Glide && now == prev {
                SetCursorPos(origin.x, origin.y)?;
            }
            ensure!(
                sent == u32::from(count.clamp(1, 2)) * 2,
                "pointer action interrupted"
            );
        }
        Ok(())
    }
}

#[test]
fn strict_defaults_never_fall_through() {
    for key in [None, Some("dual"), Some("bad")] {
        let mode = Mode::parse(key);
        assert_eq!(mode, Mode::Dual);
        assert!(
            mode.click(
                Window { id: 0, pid: 0 },
                (0, 0),
                Button::Left,
                1,
                || panic!("physical dispatch")
            )
            .is_err()
        );
    }
}
