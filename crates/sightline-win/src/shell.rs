//! Own the tray icon and thread hotkeys on a separate message pump.
use super::*;
use std::{
    os::windows::io::{FromRawHandle, OwnedHandle},
    sync::mpsc,
};
use windows::{
    Win32::{
        System::Threading::CreateMutexW,
        UI::{Input::KeyboardAndMouse::*, Shell::*},
    },
    core::w,
};

pub enum Event {
    Toggle,
    Show,
    Settings,
    NewChat,
    Quit,
    Stop,
    Mic,
    Prompt,
}
const TRAY: u32 = WM_APP + 101;
const RESTORE: u32 = WM_APP + 102;
const EXIT: u32 = WM_APP + 103;
const TITLE: windows::core::PCWSTR = w!("Sightline.Mirage.Tray");

pub struct Shell {
    pub events: mpsc::Receiver<Event>,
    window: isize,
    _instance: Instance,
}
impl Drop for Shell {
    fn drop(&mut self) {
        unsafe {
            let _ = PostMessageW(Some(HWND(self.window as _)), EXIT, WPARAM(0), LPARAM(0));
        }
    }
}

fn icon() -> Result<HICON> {
    let bytes = include_bytes!("../../../sightline/sightline.ico");
    for record in bytes[6..]
        .as_chunks::<16>()
        .0
        .iter()
        .take(u16::from_le_bytes([bytes[4], bytes[5]]) as usize)
    {
        if record[0] == 32 || record[0] == 16 {
            let size = u32::from_le_bytes(record[8..12].try_into()?) as usize;
            let start = u32::from_le_bytes(record[12..16].try_into()?) as usize;
            return Ok(unsafe {
                CreateIconFromResourceEx(
                    &bytes[start..start + size],
                    true,
                    0x30000,
                    16,
                    16,
                    LR_DEFAULTCOLOR,
                )?
            });
        }
    }
    anyhow::bail!("missing tray icon")
}

fn menu(h: HWND) -> Result<Option<Event>> {
    unsafe {
        let mut p = POINT::default();
        GetCursorPos(&mut p)?;
        let m = CreatePopupMenu()?;
        for (i, label) in [
            w!("Show / Hide Sightline"),
            w!("Settings"),
            w!("New chat"),
            w!("Quit Sightline"),
        ]
        .into_iter()
        .enumerate()
        {
            AppendMenuW(m, MF_STRING, i + 1, label)?;
        }
        let cmd = TrackPopupMenu(m, TPM_RETURNCMD | TPM_RIGHTBUTTON, p.x, p.y, None, h, None).0;
        DestroyMenu(m)?;
        Ok(match cmd {
            1 => Some(Event::Toggle),
            2 => Some(Event::Settings),
            3 => Some(Event::NewChat),
            4 => Some(Event::Quit),
            _ => None,
        })
    }
}

/// Reserve the process slot before showing UI. No tray or hotkeys until first paint.
pub struct Instance {
    _mutex: OwnedHandle,
}

impl Instance {
    pub fn acquire() -> Result<Option<Self>> {
        unsafe {
            let mutex = CreateMutexW(None, false, w!("Local\\SightlineSingleInstance"))?;
            let existing = GetLastError() == ERROR_ALREADY_EXISTS;
            let guard = OwnedHandle::from_raw_handle(mutex.0);
            if existing {
                // During startup the first process is already showing its bar but
                // may not have created the hidden tray window yet.
                if let Ok(h) = FindWindowW(w!("STATIC"), TITLE) {
                    PostMessageW(Some(h), RESTORE, WPARAM(0), LPARAM(0))?;
                }
                return Ok(None);
            }
            Ok(Some(Self { _mutex: guard }))
        }
    }

    pub fn start_shell(self) -> Result<Shell> {
        let (tx, events) = mpsc::channel();
        let (ready, rx) = mpsc::channel();
        std::thread::spawn(move || {
            if let Err(e) = pump(tx, &ready) {
                let _ = ready.send(Err(e));
            }
        });
        Ok(Shell {
            events,
            window: rx.recv()??,
            _instance: self,
        })
    }
}

fn pump(tx: mpsc::Sender<Event>, ready: &mpsc::Sender<Result<isize>>) -> Result<()> {
    unsafe {
        let h = CreateWindowExW(
            WS_EX_TOOLWINDOW,
            w!("STATIC"),
            TITLE,
            WS_POPUP,
            0,
            0,
            0,
            0,
            None,
            None,
            None,
            None,
        )?;
        RegisterHotKey(Some(h), 1, MOD_SHIFT | MOD_NOREPEAT, 0x1b)?;
        RegisterHotKey(Some(h), 2, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0x47)?;
        RegisterHotKey(
            Some(h),
            3,
            MOD_CONTROL | MOD_ALT | MOD_SHIFT | MOD_NOREPEAT,
            0x47,
        )?;
        let mut data = NOTIFYICONDATAW {
            cbSize: size_of::<NOTIFYICONDATAW>() as u32,
            hWnd: h,
            uID: 1,
            uFlags: NIF_ICON | NIF_MESSAGE | NIF_TIP,
            uCallbackMessage: TRAY,
            hIcon: icon()?,
            ..Default::default()
        };
        for (slot, c) in data.szTip.iter_mut().zip("Sightline".encode_utf16()) {
            *slot = c;
        }
        Shell_NotifyIconW(NIM_ADD, &data).ok()?;
        let _ = ready.send(Ok(h.0 as isize));
        let mut msg = MSG::default();
        while GetMessageW(&mut msg, None, 0, 0).0 > 0 {
            let event = match msg.message {
                EXIT => break,
                RESTORE => Some(Event::Show),
                WM_HOTKEY => match msg.wParam.0 {
                    1 => Some(Event::Stop),
                    2 => Some(Event::Mic),
                    3 => Some(Event::Prompt),
                    _ => None,
                },
                TRAY => match msg.lParam.0 as u32 {
                    WM_LBUTTONUP => Some(Event::Toggle),
                    WM_RBUTTONUP => menu(h).ok().flatten(),
                    _ => None,
                },
                _ => {
                    DispatchMessageW(&msg);
                    None
                }
            };
            if let Some(e) = event
                && tx.send(e).is_err()
            {
                break;
            }
        }
        let _ = Shell_NotifyIconW(NIM_DELETE, &data);
        let _ = DestroyIcon(data.hIcon);
        DestroyWindow(h)?;
    }
    Ok(())
}

fn popup_flags(style: u32) -> u32 {
    let frame = WS_CAPTION
        | WS_THICKFRAME
        | WS_MINIMIZEBOX
        | WS_MAXIMIZEBOX
        | WS_SYSMENU
        | WS_BORDER
        | WS_DLGFRAME;
    (style & !frame.0) | WS_POPUP.0
}

fn tool_flags(ex: u32, no_activate: bool) -> u32 {
    let flags =
        (ex | WS_EX_TOOLWINDOW.0) & !(WS_EX_APPWINDOW | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE).0;
    if no_activate {
        flags | WS_EX_NOACTIVATE.0
    } else {
        flags
    }
}

// Prevent even one decorated paint between the backend's style changes and
// the next timer tick. Windows supplies a writable STYLESTRUCT for this message.
unsafe extern "system" fn keep_popup(
    hwnd: HWND,
    msg: u32,
    wp: WPARAM,
    lp: LPARAM,
    id: usize,
    quiet: usize,
) -> LRESULT {
    unsafe {
        if msg == WM_STYLECHANGING && lp.0 != 0 {
            let change = &mut *(lp.0 as *mut STYLESTRUCT);
            if wp.0 as i32 == GWL_STYLE.0 {
                change.styleNew = popup_flags(change.styleNew);
            } else if wp.0 as i32 == GWL_EXSTYLE.0 {
                change.styleNew = tool_flags(change.styleNew, quiet != 0);
            }
        } else if msg == WM_NCDESTROY {
            let _ = RemoveWindowSubclass(hwnd, Some(keep_popup), id);
        }
        DefSubclassProc(hwnd, msg, wp, lp)
    }
}

/// winit may restore its cached window flags on show, resize or a DPI change.
/// Read both sets every time, but only invalidate the frame on a change.
pub fn frameless_window_style(id: isize, no_activate: bool) -> Result<bool> {
    let h = HWND(id as _);
    unsafe {
        let old = GetWindowLongW(h, GWL_STYLE) as u32;
        let ex = GetWindowLongW(h, GWL_EXSTYLE) as u32;
        let style = popup_flags(old);
        let extended = tool_flags(ex, no_activate);
        if old == style && ex == extended && ex & WS_EX_TOPMOST.0 != 0 {
            return Ok(false);
        }
        SetWindowSubclass(h, Some(keep_popup), 1, usize::from(no_activate)).ok()?;
        if old != style {
            SetWindowLongW(h, GWL_STYLE, style as i32);
        }
        if ex != extended {
            SetWindowLongW(h, GWL_EXSTYLE, extended as i32);
        }
        SetWindowPos(
            h,
            Some(HWND_TOPMOST),
            0,
            0,
            0,
            0,
            SWP_NOACTIVATE | SWP_NOMOVE | SWP_NOSIZE | SWP_FRAMECHANGED,
        )?;
    }
    Ok(true)
}
#[test]
fn embedded_icon_is_loadable() -> Result<()> {
    unsafe {
        DestroyIcon(icon()?)?;
    }
    Ok(())
}
