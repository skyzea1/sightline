use super::*;
use anyhow::Context;
use windows::Win32::{
    Graphics::Gdi::*,
    Storage::Xps::{PRINT_WINDOW_FLAGS, PrintWindow},
};
const PW_RENDERFULLCONTENT: PRINT_WINDOW_FLAGS = PRINT_WINDOW_FLAGS(2);

pub(super) struct Dib {
    pub dc: HDC,
    bitmap: HBITMAP,
    old: HGDIOBJ,
    bits: *mut u8,
    len: usize,
}
impl Dib {
    pub fn new(width: i32, height: i32) -> Result<Self> {
        ensure!(
            width > 0 && height > 0 && i64::from(width) * i64::from(height) <= 64 * 1024 * 1024,
            "invalid bitmap size"
        );
        let info = BITMAPINFO {
            bmiHeader: BITMAPINFOHEADER {
                biSize: size_of::<BITMAPINFOHEADER>() as u32,
                biWidth: width,
                biHeight: -height,
                biPlanes: 1,
                biBitCount: 32,
                biCompression: BI_RGB.0,
                ..Default::default()
            },
            ..Default::default()
        };
        let mut bits = std::ptr::null_mut();
        unsafe {
            let bitmap = CreateDIBSection(None, &info, DIB_RGB_COLORS, &mut bits, None, 0)?;
            let dc = CreateCompatibleDC(None);
            let old = SelectObject(dc, bitmap.into());
            if old.0.is_null() {
                let _ = DeleteDC(dc);
                let _ = DeleteObject(bitmap.into());
                anyhow::bail!("cannot select bitmap")
            }
            Ok(Self {
                dc,
                bitmap,
                old,
                bits: bits.cast(),
                len: (width * height * 4) as usize,
            })
        }
    }
    pub fn bytes(&mut self) -> &mut [u8] {
        // Top-down, packed 32-bit DIB. Complete any outstanding GDI writes first.
        unsafe {
            let _ = GdiFlush();
            std::slice::from_raw_parts_mut(self.bits, self.len)
        }
    }
}

impl Drop for Dib {
    fn drop(&mut self) {
        unsafe {
            SelectObject(self.dc, self.old);
            let _ = DeleteObject(self.bitmap.into());
            let _ = DeleteDC(self.dc);
        }
    }
}

pub struct Frame {
    pub bounds: Rect,
    pub rgb: Vec<u8>,
}
fn blank(bytes: &[u8]) -> bool {
    bytes.as_chunks::<4>().0.iter().all(|p| p[..3] == [0, 0, 0])
}
fn unobstructed(w: Window, r: Rect) -> bool {
    // Conservative: any visible overlapping window above the target disallows a desktop read.
    let mut current = w.raw();
    for _ in 0..512 {
        unsafe {
            let Ok(prev) = GetWindow(current, GW_HWNDPREV) else {
                return true;
            };
            current = prev;
            if !IsWindowVisible(prev).as_bool() || IsIconic(prev).as_bool() {
                continue;
            }
            let mut other = RECT::default();
            if GetWindowRect(prev, &mut other).is_err()
                || (other.left < r.2 && other.right > r.0 && other.bottom > r.1 && other.top < r.3)
            {
                return false;
            }
        }
    }
    false
}
/// Capture the native window including its non-client area. No desktop fallback.
pub fn print_window(id: isize) -> Result<Frame> {
    let hwnd = HWND(id as _);
    let mut r = RECT::default();
    unsafe { GetWindowRect(hwnd, &mut r)? };
    let bounds = Rect(r.left, r.top, r.right, r.bottom);
    let mut dib = Dib::new(bounds.width(), bounds.height())?;
    dib.bytes().fill(0);
    ensure!(
        unsafe { PrintWindow(hwnd, dib.dc, PW_RENDERFULLCONTENT).as_bool() },
        "PrintWindow failed"
    );
    let rgb = dib
        .bytes()
        .as_chunks::<4>()
        .0
        .iter()
        .flat_map(|p| [p[2], p[1], p[0]])
        .collect();
    Ok(Frame { bounds, rgb })
}

pub fn capture(w: Window) -> Result<Frame> {
    let h = w.check()?;
    let bounds = w.bounds()?;
    let mut r = RECT::default();
    unsafe {
        GetWindowRect(h, &mut r)?;
    }
    let width = r.right - r.left;
    let height = r.bottom - r.top;
    let mut dib = Dib::new(width, height)?;
    dib.bytes().fill(0);
    if !unsafe { PrintWindow(h, dib.dc, PW_RENDERFULLCONTENT).as_bool() } || blank(dib.bytes()) {
        ensure!(
            unobstructed(w, bounds),
            "covered window returned a blank image"
        );
        unsafe {
            let screen = GetDC(None);
            ensure!(!screen.0.is_null(), "screen unavailable");
            let copied = BitBlt(
                dib.dc,
                0,
                0,
                width,
                height,
                Some(screen),
                r.left,
                r.top,
                SRCCOPY,
            );
            ReleaseDC(None, screen);
            copied?;
        }
        ensure!(
            unobstructed(w, bounds) && !blank(dib.bytes()),
            "desktop unavailable"
        );
    }
    ensure!(w.bounds()? == bounds, "window moved during capture");
    let bytes = dib.bytes();
    let mut rgb = Vec::new();
    for y in bounds.1..bounds.3 {
        let start = usize::try_from((y - r.top) * width + bounds.0 - r.left)? * 4;
        let row = bytes
            .get(start..start + bounds.width() as usize * 4)
            .context("invalid frame bounds")?;
        for p in row.as_chunks::<4>().0.iter() {
            rgb.extend([p[2], p[1], p[0]]);
        }
    }
    Ok(Frame { bounds, rgb })
}

#[test]
fn black_frame_ignores_alpha() {
    assert!(blank(&[0, 0, 0, 255]));
    assert!(!blank(&[1, 0, 0, 0]));
}
