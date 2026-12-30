# Background Multitasking: True 2-Cursor Architecture & Per-Window Vision

Sightline (`v2.0.4+`) uses a **3-tier background execution pipeline** paired with **Per-Window Background Vision (`PrintWindow`)** so it can see, read, click, scroll, and type inside a pinned background window even while another application is covering it—without stealing your physical mouse or keyboard.

## 1. Mouse Cursor Modes (`Settings → Advanced & API settings → Mouse cursor`)

| Mode | Behavior |
|---|---|
| **Dual cursor (Strict)** *(default)* | Runs exclusively via `PrintWindow` + Tier-1 UIA + Tier-2 `PostMessageW` with the Virtual Ghost Cursor. **Strictly forbidden** from calling `SetCursorPos`, `SendInput`, or `SetForegroundWindow`. If a stubborn app rejects both UIA and `PostMessageW`, Sightline shows a non-intrusive **`Needs focus · Click to allow`** prompt on the floating pill instead of hijacking your mouse. |
| **Keep mine (UIA + PostMsg + snap)** | Tries Tier-1 UIA and Tier-2 `PostMessageW` first; only falls back to a sub-50ms micro-click + instant cursor snap-back as a last resort when you are idle. |
| **Snap-back only** | Always clicks visually and returns your pointer right away. |
| **Normal (glide)** | Classic visible animated cursor glide in the foreground. |

## 2. 3-Tier Execution Pipeline

1. **Tier 1 — UI Automation Patterns (`sightline/eyes.py`):** Invokes cached `IUIAutomationElement` references (`InvokePattern`, `TogglePattern`, `SelectionItemPattern`, `ValuePattern.SetValue`) in `<1ms` directly on the pinned `HWND` without moving the mouse or changing focus.
2. **Tier 2 — Win32 `PostMessageW` Injection (`sightline/bg_win.py`):** Resolves the deepest child window (`ChildWindowFromPointEx` + `ScreenToClient`) and injects `WM_MOUSEMOVE` / `WM_LBUTTONDOWN` / `WM_LBUTTONUP` / `WM_MOUSEWHEEL` / `WM_CHAR` directly into the pinned window without `SetCursorPos`, `SendInput`, or `SetForegroundWindow`.
3. **Tier 3 — Optional Physical Snap-Back:** Used only in `Keep mine` / `Snap-back only` / `Normal` modes (never in `Dual cursor (Strict)`).

## 3. Per-Window Background Vision (`PrintWindow`)

- When a task is pinned to a background `HWND`, Sightline captures that window directly via Win32 `PrintWindow(hwnd, hdc, PW_RENDERFULLCONTENT)` (`0x00000002`)—rendering DWM and Chromium GPU-accelerated pages even while covered by another app.
- Vision coordinates map relative to `GetWindowRect(hwnd)` so pixel clicks align accurately.
- **Minimized windows:** Windows does not render minimized surfaces (`IsIconic`), so Sightline warns cleanly instead of yanking focus.
- **DRM / all-black frames:** Automatically falls back to `BitBlt`, or desktop capture when unobstructed.

## 4. Virtual Ghost Cursor (2nd Cursor UX)

- Runs on a click-through layered overlay (`WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE`), excluded from screenshots.
- Glides smoothly between consecutive Tier-1 / Tier-2 targets with a single crisp pearl-white pointer, rounded target highlight, click ripple, and optional rounded `"Sightline"` pill badge (**Settings → Advanced & API settings → Ghost cursor name tag**).
