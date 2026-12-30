"""True 2-Cursor background window engine: Per-window PrintWindow vision + Tier-2 PostMessageW input injection."""
from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes

import numpy as np

PW_RENDERFULLCONTENT = 0x00000002
SRCCOPY = 0x00CC0020
DIB_RGB_COLORS = 0

CWP_SKIPINVISIBLE = 0x0001
CWP_SKIPTRANSPARENT = 0x0004

WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208
WM_VSCROLL = 0x0115
WM_MOUSEWHEEL = 0x020A
WM_MOUSEHWHEEL = 0x020E
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_CHAR = 0x0102
WM_UNICHAR = 0x0109

SB_TOP = 6
SB_BOTTOM = 7

MK_LBUTTON = 0x0001
MK_RBUTTON = 0x0002
MK_MBUTTON = 0x0010
VK_RETURN = 0x0D
VK_TAB = 0x09
EM_SETSEL = 0x00B1
WM_APPCOMMAND = 0x0319
APPCOMMAND_BROWSER_BACKWARD = 1 << 16
APPCOMMAND_BROWSER_FORWARD = 2 << 16
GA_ROOT = 2

VK_BACK = 0x08
VK_ESCAPE = 0x1B
VK_SPACE = 0x20
VK_PRIOR = 0x21
VK_NEXT = 0x22
VK_END = 0x23
VK_HOME = 0x24
VK_LEFT = 0x25
VK_UP = 0x26
VK_RIGHT = 0x27
VK_DOWN = 0x28
VK_DELETE = 0x2E

_BG_VK_MAP = {
    "esc": VK_ESCAPE, "escape": VK_ESCAPE,
    "enter": VK_RETURN, "return": VK_RETURN,
    "tab": VK_TAB, "space": VK_SPACE,
    "backspace": VK_BACK, "back": VK_BACK,
    "delete": VK_DELETE, "del": VK_DELETE,
    "home": VK_HOME, "end": VK_END,
    "pageup": VK_PRIOR, "pgup": VK_PRIOR,
    "pagedown": VK_NEXT, "pgdn": VK_NEXT,
    "left": VK_LEFT, "up": VK_UP, "right": VK_RIGHT, "down": VK_DOWN,
}


def makelparam(x: int, y: int) -> int:
    """Pack signed 16-bit client coordinates into a Win32 LPARAM."""
    return ((int(y) & 0xFFFF) << 16) | (int(x) & 0xFFFF)


def is_blank_frame(rgb: np.ndarray | None) -> bool:
    """True when PrintWindow/BitBlt returned an empty or all-black surface (e.g. DRM/DirectX)."""
    if rgb is None or rgb.size == 0:
        return True
    return int(rgb.max()) == 0


def cursor_mode_of(config: dict[str, str]) -> str:
    """Active cursor mode: 'dual' (strict zero-steal, default), 'keep', 'snap', or 'glide'."""
    m = (config.get("SIGHTLINE_CURSOR_MODE") or "dual").strip().lower()
    return m if m in ("dual", "keep", "snap", "glide") else "dual"


if sys.platform == "win32":
    _user32 = ctypes.windll.user32
    _gdi32 = ctypes.windll.gdi32

    class _BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", wintypes.LONG),
            ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    _user32.GetWindowDC.argtypes = [wintypes.HWND]
    _user32.GetWindowDC.restype = wintypes.HDC
    _user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    _user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
    _user32.PrintWindow.restype = wintypes.BOOL
    _user32.IsIconic.argtypes = [wintypes.HWND]
    _user32.IsIconic.restype = wintypes.BOOL
    _user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user32.GetWindowRect.restype = wintypes.BOOL
    _user32.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    _user32.ScreenToClient.restype = wintypes.BOOL
    _user32.ChildWindowFromPointEx.argtypes = [wintypes.HWND, wintypes.POINT, wintypes.UINT]
    _user32.ChildWindowFromPointEx.restype = wintypes.HWND
    _user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _user32.PostMessageW.restype = wintypes.BOOL
    _user32.WindowFromPoint.argtypes = [wintypes.POINT]
    _user32.WindowFromPoint.restype = wintypes.HWND
    _user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    _user32.GetAncestor.restype = wintypes.HWND
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD

    _gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    _gdi32.CreateCompatibleDC.restype = wintypes.HDC
    _gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
    _gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    _gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    _gdi32.SelectObject.restype = wintypes.HGDIOBJ
    _gdi32.BitBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
    _gdi32.BitBlt.restype = wintypes.BOOL
    _gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    _gdi32.DeleteDC.argtypes = [wintypes.HDC]

    def is_minimized(hwnd: int) -> bool:
        return bool(hwnd and _user32.IsIconic(hwnd))

    def window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
        if not hwnd:
            return None
        r = wintypes.RECT()
        if not _user32.GetWindowRect(hwnd, ctypes.byref(r)):
            return None
        if r.right <= r.left or r.bottom <= r.top:
            return None
        return (int(r.left), int(r.top), int(r.right), int(r.bottom))

    def capture_window(hwnd: int) -> tuple[np.ndarray | None, tuple[int, int, int, int] | None, str]:
        """Capture a pinned window's contents directly via PrintWindow(PW_RENDERFULLCONTENT), even when covered."""
        if not hwnd:
            return None, None, "no_hwnd"
        if is_minimized(hwnd):
            return None, window_rect(hwnd), "minimized"
        rect = window_rect(hwnd)
        if not rect:
            return None, None, "invalid_rect"
        w, h = rect[2] - rect[0], rect[3] - rect[1]
        if w < 2 or h < 2 or w > 12000 or h > 12000:
            return None, rect, "invalid_size"

        win_dc = _user32.GetWindowDC(hwnd)
        mem_dc = _gdi32.CreateCompatibleDC(win_dc or None)
        bits = ctypes.c_void_p()
        hdr = _BITMAPINFOHEADER(ctypes.sizeof(_BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        hbmp = _gdi32.CreateDIBSection(mem_dc, ctypes.byref(hdr), DIB_RGB_COLORS, ctypes.byref(bits), None, 0)
        old_obj = None
        try:
            if not hbmp or not bits.value:
                return None, rect, "dib_failed"
            old_obj = _gdi32.SelectObject(mem_dc, hbmp)
            ok = bool(_user32.PrintWindow(hwnd, mem_dc, PW_RENDERFULLCONTENT))
            buf_size = w * h * 4
            raw = ctypes.string_at(bits.value, buf_size)
            arr = np.frombuffer(raw, dtype=np.uint8).reshape((h, w, 4))
            rgb = arr[:, :, 2::-1].copy()
            if ok and not is_blank_frame(rgb):
                return rgb, rect, "printwindow"
            # Secondary fallback: BitBlt directly from window DC
            if win_dc and _gdi32.BitBlt(mem_dc, 0, 0, w, h, win_dc, 0, 0, SRCCOPY):
                raw2 = ctypes.string_at(bits.value, buf_size)
                arr2 = np.frombuffer(raw2, dtype=np.uint8).reshape((h, w, 4))
                rgb2 = arr2[:, :, 2::-1].copy()
                if not is_blank_frame(rgb2):
                    return rgb2, rect, "bitblt"
            return None, rect, "blank"
        finally:
            if old_obj:
                _gdi32.SelectObject(mem_dc, old_obj)
            if hbmp:
                _gdi32.DeleteObject(hbmp)
            if mem_dc:
                _gdi32.DeleteDC(mem_dc)
            if win_dc:
                _user32.ReleaseDC(hwnd, win_dc)

    def resolve_child_target(root_hwnd: int, screen_x: int, screen_y: int) -> tuple[int, int, int]:
        """Resolve deepest child HWND under (screen_x, screen_y) and return (target_hwnd, client_x, client_y)."""
        cur = int(root_hwnd)
        for _ in range(8):
            pt = wintypes.POINT(int(screen_x), int(screen_y))
            if not _user32.ScreenToClient(cur, ctypes.byref(pt)):
                break
            child = int(_user32.ChildWindowFromPointEx(cur, pt, CWP_SKIPINVISIBLE | CWP_SKIPTRANSPARENT) or 0)
            if not child or child == cur:
                return cur, int(pt.x), int(pt.y)
            cur = child
        pt = wintypes.POINT(int(screen_x), int(screen_y))
        _user32.ScreenToClient(cur, ctypes.byref(pt))
        return cur, int(pt.x), int(pt.y)

    def post_click(root_hwnd: int, screen_x: int, screen_y: int, button: str = "left", count: int = 1) -> bool:
        """Tier-2 background click via PostMessageW (zero SetCursorPos, zero SendInput, zero SetForegroundWindow)."""
        if not root_hwnd or is_minimized(root_hwnd):
            return False
        target, cx, cy = resolve_child_target(root_hwnd, screen_x, screen_y)
        lp = makelparam(cx, cy)
        _user32.PostMessageW(target, WM_MOUSEMOVE, 0, lp)
        time.sleep(0.025)  # brief hover wake-up for hover-only video/web controls (e.g. YouTube)
        if button == "right":
            down, up, mk = WM_RBUTTONDOWN, WM_RBUTTONUP, MK_RBUTTON
        elif button == "middle":
            down, up, mk = WM_MBUTTONDOWN, WM_MBUTTONUP, MK_MBUTTON
        else:
            down, up, mk = WM_LBUTTONDOWN, WM_LBUTTONUP, MK_LBUTTON
        ok = True
        for i in range(max(1, int(count))):
            msg_down = WM_LBUTTONDBLCLK if (i == 1 and button == "left") else down
            ok &= bool(_user32.PostMessageW(target, msg_down, mk, lp))
            ok &= bool(_user32.PostMessageW(target, up, 0, lp))
        return ok

    def post_scroll(root_hwnd: int, screen_x: int, screen_y: int, dx: int = 0, dy: int = 0) -> bool:
        """Tier-2 background scroll via WM_MOUSEWHEEL / WM_MOUSEHWHEEL (zero cursor movement)."""
        if not root_hwnd or is_minimized(root_hwnd):
            return False
        target, _, _ = resolve_child_target(root_hwnd, screen_x, screen_y)
        lp = makelparam(screen_x, screen_y)
        ok = False
        if dy:
            delta = int(dy * 120)
            wp = (delta & 0xFFFF) << 16
            ok |= bool(_user32.PostMessageW(target, WM_MOUSEWHEEL, wp, lp))
        if dx:
            delta = int(dx * 120)
            wp = (delta & 0xFFFF) << 16
            ok |= bool(_user32.PostMessageW(target, WM_MOUSEHWHEEL, wp, lp))
        return ok

    def post_type(root_hwnd: int, text: str, screen_x: int | None = None, screen_y: int | None = None) -> bool:
        """Tier-2 background typing via WM_CHAR directly to the target child HWND (zero foreground steal)."""
        if not root_hwnd or not text or is_minimized(root_hwnd):
            return False
        target = int(root_hwnd)
        if screen_x is not None and screen_y is not None:
            target, cx, cy = resolve_child_target(root_hwnd, screen_x, screen_y)
            lp = makelparam(cx, cy)
            _user32.PostMessageW(target, WM_MOUSEMOVE, 0, lp)
            _user32.PostMessageW(target, WM_LBUTTONDOWN, MK_LBUTTON, lp)
            _user32.PostMessageW(target, WM_LBUTTONUP, 0, lp)
            if not text.endswith("\n"):
                _user32.PostMessageW(target, EM_SETSEL, 0, -1)
        ok = True
        for ch in text:
            if ch == "\n":
                ok &= bool(_user32.PostMessageW(target, WM_KEYDOWN, VK_RETURN, 0))
                ok &= bool(_user32.PostMessageW(target, WM_KEYUP, VK_RETURN, 0))
            elif ch == "\t":
                ok &= bool(_user32.PostMessageW(target, WM_KEYDOWN, VK_TAB, 0))
                ok &= bool(_user32.PostMessageW(target, WM_KEYUP, VK_TAB, 0))
            else:
                code = ord(ch)
                if code <= 0xFFFF:
                    ok &= bool(_user32.PostMessageW(target, WM_CHAR, code, 0))
                else:
                    ok &= bool(_user32.PostMessageW(target, WM_UNICHAR, code, 0))
        return ok
    def post_hover(root_hwnd: int, screen_x: int, screen_y: int) -> bool:
        """Send a background WM_MOUSEMOVE hover wake-up without moving the real cursor."""
        if not root_hwnd or is_minimized(root_hwnd):
            return False
        target, cx, cy = resolve_child_target(root_hwnd, screen_x, screen_y)
        return bool(_user32.PostMessageW(target, WM_MOUSEMOVE, 0, makelparam(cx, cy)))

    def post_scroll_edge(root_hwnd: int, screen_x: int, screen_y: int, edge: str = "top") -> bool:
        """Scroll a background window to top or bottom via WM_VSCROLL + large wheel + VK_HOME/END (zero focus steal)."""
        if not root_hwnd or is_minimized(root_hwnd):
            return False
        target, cx, cy = resolve_child_target(root_hwnd, screen_x, screen_y)
        to_top = edge != "bottom"
        ok = bool(_user32.PostMessageW(target, WM_VSCROLL, SB_TOP if to_top else SB_BOTTOM, 0))
        wheel_steps = 24 if to_top else -24
        ok |= post_scroll(root_hwnd, screen_x, screen_y, 0, wheel_steps)
        vk = VK_HOME if to_top else VK_END
        _user32.PostMessageW(target, WM_KEYDOWN, vk, 0)
        _user32.PostMessageW(target, WM_KEYUP, vk, 0)
        return ok

    def post_drag(root_hwnd: int, x1: int, y1: int, x2: int, y2: int, steps: int = 8) -> bool:
        """Interpolated background drag via PostMessageW (zero SetCursorPos, zero SetForegroundWindow)."""
        if not root_hwnd or is_minimized(root_hwnd):
            return False
        target, cx1, cy1 = resolve_child_target(root_hwnd, x1, y1)
        pt2 = wintypes.POINT(int(x2), int(y2))
        if not _user32.ScreenToClient(target, ctypes.byref(pt2)):
            return False
        cx2, cy2 = int(pt2.x), int(pt2.y)
        n = max(2, steps)
        ok = bool(_user32.PostMessageW(target, WM_MOUSEMOVE, 0, makelparam(cx1, cy1)))
        time.sleep(0.02)
        ok &= bool(_user32.PostMessageW(target, WM_LBUTTONDOWN, MK_LBUTTON, makelparam(cx1, cy1)))
        for i in range(1, n + 1):
            ix = round(cx1 + (cx2 - cx1) * i / n)
            iy = round(cy1 + (cy2 - cy1) * i / n)
            ok &= bool(_user32.PostMessageW(target, WM_MOUSEMOVE, MK_LBUTTON, makelparam(ix, iy)))
            time.sleep(0.012)
        ok &= bool(_user32.PostMessageW(target, WM_LBUTTONUP, 0, makelparam(cx2, cy2)))
        return ok
    def post_key(root_hwnd: int, combo: str) -> bool:
        """Send a background key or supported chord via PostMessageW (zero foreground focus stealing)."""
        if not root_hwnd or is_minimized(root_hwnd):
            return False
        norm_c = (combo or "").strip().lower().replace(" ", "")
        if not norm_c:
            return False
        if norm_c in ("alt+left", "browser_back"):
            return bool(_user32.PostMessageW(root_hwnd, WM_APPCOMMAND, root_hwnd, APPCOMMAND_BROWSER_BACKWARD))
        if norm_c in ("alt+right", "browser_forward"):
            return bool(_user32.PostMessageW(root_hwnd, WM_APPCOMMAND, root_hwnd, APPCOMMAND_BROWSER_FORWARD))
        if norm_c == "ctrl+a":
            return bool(_user32.PostMessageW(root_hwnd, EM_SETSEL, 0, -1))
        if "+" in norm_c:
            return False
        vk = _BG_VK_MAP.get(norm_c)
        if vk is None and len(norm_c) == 1 and norm_c.isalnum():
            vk = ord(norm_c.upper())
        if vk is None:
            return False
        ok = bool(_user32.PostMessageW(root_hwnd, WM_KEYDOWN, vk, 0))
        ok &= bool(_user32.PostMessageW(root_hwnd, WM_KEYUP, vk, 0))
        return ok

    def root_window_at(screen_x: int, screen_y: int) -> int:
        """Return the top-level root HWND visible at (screen_x, screen_y)."""
        hit = _user32.WindowFromPoint(wintypes.POINT(int(screen_x), int(screen_y)))
        if not hit:
            return 0
        root = _user32.GetAncestor(hit, GA_ROOT)
        return int(root or hit)

    def is_point_occluded(pinned_hwnd: int, screen_x: int, screen_y: int, own_pids: set[int] | None = None) -> bool:
        """True when (screen_x, screen_y) is covered by a different app window on top of pinned_hwnd."""
        if not pinned_hwnd:
            return False
        top = root_window_at(screen_x, screen_y)
        if not top or top == int(pinned_hwnd):
            return False
        if own_pids:
            pid = wintypes.DWORD(0)
            _user32.GetWindowThreadProcessId(top, ctypes.byref(pid))
            if int(pid.value) in own_pids:
                return False
        return True

    def is_window_occluded(pinned_hwnd: int, rect: tuple[int, int, int, int], own_pids: set[int] | None = None) -> bool:
        """True when the pinned window's center and corners are covered by another app in front."""
        l, t, r, b = rect
        if r - l < 20 or b - t < 20:
            return True
        mx, my = (l + r) // 2, (t + b) // 2
        pts = ((mx, my), (l + 16, t + 16), (r - 16, t + 16), (l + 16, b - 16), (r - 16, b - 16))
        covered = sum(1 for px, py in pts if is_point_occluded(pinned_hwnd, px, py, own_pids))
        return covered >= 4
else:
    def is_minimized(hwnd: int) -> bool:
        return False

    def window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
        return None

    def capture_window(hwnd: int) -> tuple[np.ndarray | None, tuple[int, int, int, int] | None, str]:
        return None, None, "unsupported_os"

    def resolve_child_target(root_hwnd: int, screen_x: int, screen_y: int) -> tuple[int, int, int]:
        return root_hwnd, screen_x, screen_y

    def post_click(root_hwnd: int, screen_x: int, screen_y: int, button: str = "left", count: int = 1) -> bool:
        return False

    def post_scroll(root_hwnd: int, screen_x: int, screen_y: int, dx: int = 0, dy: int = 0) -> bool:
        return False

    def post_type(root_hwnd: int, text: str, screen_x: int | None = None, screen_y: int | None = None) -> bool:
        return False

    def post_hover(root_hwnd: int, screen_x: int, screen_y: int) -> bool:
        return False

    def post_scroll_edge(root_hwnd: int, screen_x: int, screen_y: int, edge: str = "top") -> bool:
        return False

    def post_drag(root_hwnd: int, x1: int, y1: int, x2: int, y2: int, steps: int = 8) -> bool:
        return False

    def post_key(root_hwnd: int, combo: str) -> bool:
        return False

    def root_window_at(screen_x: int, screen_y: int) -> int:
        return 0

    def is_point_occluded(pinned_hwnd: int, screen_x: int, screen_y: int, own_pids: set[int] | None = None) -> bool:
        return False

    def is_window_occluded(pinned_hwnd: int, rect: tuple[int, int, int, int], own_pids: set[int] | None = None) -> bool:
        return False
