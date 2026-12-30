//! Windows desktop boundary. Global input is isolated in explicit opt-in pointer modes.
#![cfg(windows)]
mod capture;
pub mod input;
pub mod overlay;
pub mod pointer;
pub mod shell;
mod uia;
use anyhow::{Result, ensure};
pub use capture::{Frame, capture, print_window};
use sightline_types::Rect;
pub use uia::{Pattern, Reader};
use windows::Win32::{Foundation::*, Graphics::Dwm::*, UI::WindowsAndMessaging::*};
use windows::core::BOOL;

pub type Point = (i32, i32);
pub const MINIMIZED: &str =
    "The pinned window is minimized. Restore it so Sightline can click in the background.";

#[derive(Debug, Clone, Copy, Eq, PartialEq, Hash)]
pub struct Window {
    pub id: isize,
    pub pid: u32,
}

impl Window {
    pub fn from_id(id: isize) -> Option<Self> {
        let mut pid = 0;
        if id == 0 {
            return None;
        }
        unsafe {
            GetWindowThreadProcessId(HWND(id as _), Some(&mut pid));
        }
        (pid != 0).then_some(Self { id, pid })
    }
    fn raw(self) -> HWND {
        HWND(self.id as _)
    }
    pub fn exists(self) -> bool {
        Self::from_id(self.id) == Some(self)
    }
    pub fn visible(self) -> bool {
        self.exists() && unsafe { IsWindowVisible(self.raw()).as_bool() }
    }
    fn check(self) -> Result<HWND> {
        ensure!(self.visible(), "pinned window closed or hidden");
        ensure!(!unsafe { IsIconic(self.raw()).as_bool() }, "{MINIMIZED}");
        Ok(self.raw())
    }
    pub fn title(self) -> String {
        let mut buf = [0; 1024];
        let n = unsafe { GetWindowTextW(self.raw(), &mut buf) };
        String::from_utf16_lossy(&buf[..n as usize])
    }
    pub fn class(self) -> String {
        let mut buf = [0; 256];
        let n = unsafe { GetClassNameW(self.raw(), &mut buf) };
        String::from_utf16_lossy(&buf[..n as usize])
    }
    pub fn bounds(self) -> Result<Rect> {
        let h = self.check()?;
        let mut r = RECT::default();
        unsafe {
            if DwmGetWindowAttribute(
                h,
                DWMWA_EXTENDED_FRAME_BOUNDS,
                (&raw mut r).cast(),
                size_of::<RECT>() as u32,
            )
            .is_err()
            {
                GetWindowRect(h, &mut r)?;
            }
        }
        Ok(Rect(r.left, r.top, r.right, r.bottom))
    }
    pub fn uncovered(self, (x, y): Point) -> bool {
        unsafe { GetAncestor(WindowFromPoint(POINT { x, y }), GA_ROOT) == self.raw() }
    }
    pub fn foreground() -> Option<Self> {
        Self::from_id(unsafe { GetForegroundWindow() }.0 as isize)
    }
    pub fn close(self) -> Result<()> {
        let h = self.check()?;
        unsafe {
            PostMessageW(Some(h), WM_CLOSE, WPARAM(0), LPARAM(0))?;
        }
        Ok(())
    }
    pub fn minimize(self) -> Result<()> {
        let h = self.check()?;
        unsafe {
            ShowWindowAsync(h, SW_SHOWMINNOACTIVE).ok()?;
        }
        Ok(())
    }
}

unsafe extern "system" fn collect(hwnd: HWND, param: LPARAM) -> BOOL {
    if let Some(win) = Window::from_id(hwnd.0 as isize)
        && win.pid != std::process::id()
        && win.visible()
        && !win.title().is_empty()
    {
        // EnumWindows calls us synchronously with the borrowed vector.
        unsafe {
            (*(param.0 as *mut Vec<Window>)).push(win);
        }
    }
    BOOL(1)
}
pub fn windows() -> Result<Vec<Window>> {
    let mut list = vec![];
    unsafe {
        EnumWindows(Some(collect), LPARAM((&raw mut list) as isize))?;
    }
    Ok(list)
}

#[test]
fn stale_window_is_never_sent_messages() {
    let invalid = Window { id: 0, pid: 0 };
    assert!(invalid.check().is_err());
    assert!(input::post_key(invalid, "enter").is_err());
    assert!(capture(invalid).is_err());
}

#[test]
fn background_messages_use_private_window() -> Result<()> {
    use windows::core::w;
    unsafe {
        let h = CreateWindowExW(
            WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW,
            w!("STATIC"),
            w!("target"),
            WS_POPUP | WS_VISIBLE,
            100,
            100,
            180,
            100,
            None,
            None,
            None,
            None,
        )?;
        let target = Window::from_id(h.0 as isize).unwrap();
        let before = GetForegroundWindow();
        let p = target.bounds()?.center();
        input::post_hover(target, p)?;
        input::post_click(target, p, input::Button::Left, 1)?;
        input::post_drag(target, p, &[(p.0 + 10, p.1)])?;
        input::post_scroll_edge(target, p, true)?;
        input::post_type(target, "a🌊", Some(p))?;
        let mut msg = MSG::default();
        let mut got = vec![];
        for _ in 0..100 {
            if !PeekMessageW(&mut msg, Some(h), 0, 0, PM_REMOVE).as_bool() {
                break;
            }
            got.push(msg.message);
            if msg.message == WM_PAINT {
                DispatchMessageW(&msg);
            }
        }
        let after = GetForegroundWindow();
        DestroyWindow(h)?;
        for m in [
            WM_MOUSEMOVE,
            WM_LBUTTONDOWN,
            WM_LBUTTONUP,
            WM_VSCROLL,
            WM_MOUSEWHEEL,
            WM_KEYDOWN,
            WM_KEYUP,
            WM_CHAR,
            WM_UNICHAR,
        ] {
            assert!(got.contains(&m), "missing message {m}");
        }
        assert!(before != h && after != h);
    }
    Ok(())
}
