# Background Multitasking, Cursorless UIA & Virtual Ghost Cursor

Sightline is designed so you can **keep working in another app or browser tab** while the agent finishes multi-step tasks (form filling, navigation, clicking buttons) in the background.

## 1. Cursor Modes (`Settings → Advanced & API settings → Mouse cursor`)

| Mode | Behavior |
|---|---|
| **Keep mine (UIA + snap)** *(default)* | Uses Windows UI Automation (UIA) patterns directly on cached element references (`InvokePattern`, `TogglePattern`, `SelectionItemPattern`, `ValuePattern.SetValue`) in the background—never stealing focus or moving your physical mouse. Falls back to a sub-50ms micro-click + instant cursor snap-back only for canvas/non-UIA visuals. |
| **Snap-back only** | Skips UIA invoke and uses fast micro-clicks that snap your pointer immediately back to where you were working. |
| **Normal (glide)** | Classic visible animated cursor glide (foreground). |

## 2. Virtual Ghost Cursor (`Show virtual cursor in UIA mode`)

When running in cursorless UIA mode, Sightline renders a lightweight, non-blocking **virtual ghost cursor** on a click-through Windows layered overlay (`WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE`):

- **Cyan ghost arrow + expanding ripple** for background UIA `click` actions.
- **Violet ghost arrow + field highlight** for background UIA `type` actions.
- **Zero interference:** Clicks pass straight through the overlay, focus is never stolen, and the overlay is excluded from screenshots (`SetWindowDisplayAffinity`).
- Toggle anytime under **Settings → Advanced & API settings → Show virtual cursor in UIA mode** (`On` by default).

## 3. Window & Browser Tab Pinning

- At the start of a task, Sightline pins the initial target window handle (`HWND`) and active Chromium `TabItem` (Edge, Chrome, Brave).
- Subsequent UIA reads refresh directly from the pinned `HWND` instead of `GetForegroundWindow()`, so switching to another window (like an editor or chat app) does **not** trigger `"the window or page changed"` or `"the user took the mouse or keyboard"`.
- Calling `focus "<tab title>"` searches open browser `TabItem` controls when the top-level window title shows a different tab, switching tabs cleanly in the background.
- If a visual fallback step genuinely needs foreground control while you are active, click **`Paused · Click to resume`** on the floating status pill whenever you are ready.
