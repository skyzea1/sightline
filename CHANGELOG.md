# Changelog

All notable changes to this fork (`skyzea1/sightline`) are documented here. Releases follow `vMAJOR.[0-9].[0-9]` versioning (see [VERSIONING.md](VERSIONING.md)).

## [v2.0.9] - 95%+ Cache Delta, Interactive Chat Scroll & Footer Pills, Z-Order Glow & Crash Recovery

### Performance & Caching
- **95%+ Prompt Cache Hit Rate:** Added smart UIA line-delta encoding (`cache.ConversationHistory.dedup_screen`) omitting unchanged controls on the same window (~75-85% fewer fresh tokens per turn) and raised batch compaction threshold to 88% (`HIGH_WATER_RATIO = 0.88`).
- **Fixed `11401 tok/s` / `9525 tok/s` TPS spike:** Streaming TPS now accumulates only multi-packet responses (`>= 8` tokens, `>= 80ms` generation time) and clamps single-packet bursts.

### UI / UX Fixes
- **Interactive Telemetry Footer Pills (Hover & Click-to-Pin Fixed):** Stopped setting `WS_EX_TRANSPARENT` (`click_through`) on the chat card while Sightline is busy — using `WS_EX_NOACTIVATE` instead so all 3 bottom telemetry pills hover, open popovers, and pin cleanly even during active tasks without stealing keyboard focus.
- **Unlocked Smooth Chat Scrolling:** Added `<MouseWheel>` scrolling to the chat transcript, preserved manual scroll position while reading earlier steps, prevented click-collapse during text selection, and fixed right-edge line padding.
- **True Native Z-Order Window Glow:** Moved the Window Glow border onto a dedicated non-topmost layered window positioned directly above `pinned_hwnd` via `GetWindow(GW_HWNDPREV)` + `SetWindowPos`, so it hugs Chrome's visible edges and tucks cleanly behind TaskSlinger/Edge (at gentle 4 fps for minimal GPU).
- **Clean Pill Status Text:** Shortened active status to `Working · Shift+Esc` / `Thinking · Shift+Esc` (zero truncation) and automatically cleared stale `Needs focus` text when a turn finishes.

### Stability & Background Multitasking
- **Fixed `crash.log` & `TypeError` resilience:** Fixed `secrets.redact_secrets` call in crash logger, null-guarded streaming chunks/window/control/regex paths across `models.py`, `runner.py`, `watch.py`, `ground.py`, and added per-step `TypeError` recovery in `agent.py`.
- **TaskSlinger Live-Graph Immunity:** `watch.check()` no longer discards `open` or `focus` actions when an unrelated foreground window's pixels tick.
- **Strict-Mode Taskbar & Browser Shortcuts:** `click taskbar "<App>"` translates cleanly to `focus`/`open`; `press ctrl+t` / `ctrl+w` / `ctrl+l` map to native Chromium UIA controls in background; Chrome permission bubble loop breaker + pinned-window close guard prevent accidental cross-window clicks.

## [v2.0.8] - Multitasking Stability, Low-GPU Overlays & Background Hotkeys

### Stability & Crash Fixes
- **Eliminated `NoneType` crashes:** Null-guarded window titles, UIA control names/values, PiP windows, and bounding rects across `agent.py`, `eyes.py`, and `runner.py`.
- **Redacted Crash Diagnostics:** Unexpected runtime exceptions now write redacted tracebacks to `%LOCALAPPDATA%\Sightline\logs\crash.log`.

### Background Multitasking & Input
- **Background `press` support (`bg_win.post_key`):** Dispatches `esc`, `enter`, `tab`, `space`, arrows, `alt+left`/`alt+right` (`WM_APPCOMMAND`), and `ctrl+a` (`EM_SETSEL`) directly to the pinned `HWND` without failing on `"another window came to the front"`.
- **Stopped 6x-7x duplicate form typing loops:** `type #id` now reads back and confirms the new field value in the step note, `post_type` selects/replaces via `EM_SETSEL(0, -1)` instead of appending, and bare `type "..."` reuses the last targeted `#id` on the pinned window.
- **No more accidental `Esc` stops while multitasking:** Pressing `Esc` in another app no longer cancels Sightline; use **`Shift+Esc`** when unfocused (plain `Esc` still stops immediately when Sightline is focused).

### GPU Performance & UI Polish
- **Slashed `dwm.exe` GPU spike (~40% -> ~2-3%):** Throttled Window Glow breathing repaints to ~7 fps (`0.14s`) instead of 83 fps while keeping ghost cursor glides smooth.
- **Z-Order Occlusion Check:** Ghost cursor and Window Glow automatically hide when the target point or pinned window is covered behind another foreground app (such as TaskSlinger or Edge).
- **Accurate Generation TPS:** Excluded network TTFT wait from output `tok/s` calculations in the telemetry bar and Session Statistics popover.

## [v2.0.7] - Cua-Style Background Dispatch, Bug Fixes & Pulsing Window Glow

### Background Multitasking Bug Fixes
- **Background `scroll top` / `scroll bottom` & zero foreground aborts:** Routed `scroll top` / `scroll bottom` directly to the pinned `HWND` via `PostMessageW` (`WM_VSCROLL` `SB_TOP`/`SB_BOTTOM` + wheel + `VK_HOME`/`VK_END`). Removed the fatal `"The window in front kept changing"` abort in `Dual cursor (Strict)` mode so working in another app never cancels background tasks.
- **Cursorless Sliders (`RangeValuePattern`) & Background `drag`:** Sliders (such as YouTube volume or seek bars) now adjust directly in the background via UIA `RangeValuePattern.SetValue()`; general drags use interpolated `PostMessageW` (`WM_LBUTTONDOWN` -> `WM_MOUSEMOVE` -> `WM_LBUTTONUP`) or return clean `background_unavailable` in Strict mode instead of stealing your mouse.
- **CLI Argument Parsing in `open`:** `open "chrome --guest https://www.youtube.com"` now splits the executable from its arguments via `shlex.split`, resolves common browsers/apps, and passes launch flags cleanly.
- **Fixed numeric `wait <seconds>`:** Explicit numeric waits (`wait 2`, `wait 3`, `wait 4`) now actually sleep in interruptible `0.1s` chunks instead of exiting after `12ms-33ms` on moving video pages.
- **Background Hover Wake-up (`WM_MOUSEMOVE`):** Added cursorless `do_hover` + pre-click hover wake-up for hover-only video player controls (like YouTube's Settings gear and Volume slider).

### Visual Feedback
- **Pulsing Cyan-to-Violet Window Glow Overlay:** Any window Sightline opens or controls is now framed by a sleek, click-through breathing cyan-to-violet border tracking `DwmGetWindowAttribute(DWMWA_EXTENDED_FRAME_BOUNDS)`, excluded from captures via `WDA_EXCLUDEFROMCAPTURE`, with a **Glow controlled window: On / Off** toggle in Settings.

## [v2.0.6] - Fast Cold Startup & Clean GUI Updater

### Performance & Startup
- **5x-8x faster cold startup for Installed builds:** Switched `Sightline-Setup.exe` from `--onefile` to an unpacked `--onedir` layout so launching Sightline after a full quit no longer extracts 60+ MB into `%TEMP%` or triggers Windows Defender temp-DLL rescans on every open.
- **Lazy startup imports:** Deferred heavy `Eyes`, `Hands`, `Overlay`, and `ForegroundStream` imports in `sightline/__main__.py` and `sightline/app.py` to the background worker thread so the floating pill renders immediately.

### Updater & UX
- **Zero black `timeout /t 1 /nobreak` console popups:** Replaced the legacy `cmd.exe` + `timeout.exe` batch loop (which spawned repeated Windows Terminal windows on Windows 11).
- **Normal GUI progress & automatic relaunch:**
  - Installed builds now download the verified `Sightline-vX.Y.Z-Setup.exe` with an in-app rounded progress bar, then launch Inno Setup's clean `/SILENT` progress dialog and **automatically reopen Sightline** when installation completes.
  - Portable builds swap in place via a completely hidden PowerShell helper (`CREATE_NO_WINDOW`, `Wait-Process`, zero console flash) and relaunch immediately.

## [v2.0.5] - 2026-12-30

### UI/UX Improvements
- **Stylized Violet/Cyan Virtual Ghost Cursor (`sightline/overlay.py`):** Removed the plain white standard arrow completely and restored Sightline's single translucent glowing violet/cyan pointer anchored cleanly to the `(x, y)` click tip—unmistakably distinct from your real Windows mouse with zero double-cursor overlap.
- **Concentric Glowing Click Ripple & Accented Pill Badge:** Restored concentric cyan/blue ripple rings at the cursor tip and upgraded the rounded `Sightline` badge to a sleek dark translucent (`rgba(20, 24, 34, 0.90)`) pill with a glowing cyan/blue accent border (`#38bdf8`).

## [v2.0.4] - 2026-12-30

### New Features
- **Per-Window Background Vision (`sightline/bg_win.py`, `sightline/eyes.py`):** Captures pinned background windows directly via Win32 `PrintWindow(PW_RENDERFULLCONTENT)` (with `BitBlt` fallback and `IsIconic` minimized detection) so Sightline sees covered Chromium/DWM apps accurately while you work on top.
- **Tier-2 `PostMessageW` Background Input (`sightline/bg_win.py`, `sightline/runner.py`):** Added client-coordinate `WM_MOUSEMOVE`/`WM_LBUTTONDOWN`/`WM_LBUTTONUP`, `WM_MOUSEWHEEL`, and `WM_CHAR` injection directly to child `HWND`s between UIA patterns and physical fallback.
- **`Dual cursor (Strict)` Mode (`sightline/panel.py`, `sightline/runner.py`, `sightline/app.py`):** New default mouse cursor mode strictly forbidden from calling `SetCursorPos`, `SendInput`, or `SetForegroundWindow`—pausing cleanly with a clickable `Needs focus · Click to allow` pill if a stubborn app rejects both UIA and `PostMessageW`.

### Documentation & Tooling
- Updated `docs/MULTITASKING.md` and `README.md` with the 3-tier execution pipeline, `PrintWindow` vision, and `Dual cursor (Strict)` mode, plus unit tests covering all 3 paths.

## [v2.0.3] - 2026-12-30

### UI/UX Improvements
- **Single Clean Ghost Cursor (`sightline/overlay.py`):** Removed the offset duplicate arrow behind the virtual ghost cursor so Sightline renders one crisp, solid pearl-white pointer with a smooth rounded element highlight and ripple.
- **Rounded Pill Name Tag & Rounded Tooltips (`sightline/ink.py`, `sightline/overlay.py`, `sightline/panel.py`):** Added GDI+ `stroke_round()` so the `Sightline` cursor badge renders as a smooth rounded `#242426` pill matching the app, and fixed `desktop.round_popup(desktop.handle(w), 0x404044, px(12))` so all `ⓘ` tooltips match the rounded dark-charcoal popover design.

### Documentation & Tooling
- Added [docs/UI_GUIDELINES.md](docs/UI_GUIDELINES.md) locking in Sightline's unified dark palette, rounded corner rules, single-cursor rule, and plain-language tooltip format for all future features.

## [v2.0.2] - 2026-12-30

### New Features
- **Gliding Mirage Virtual Ghost Cursor (`sightline/overlay.py`, `sightline/ink.py`):** Upgraded the click-through virtual cursor to smoothly glide with cubic ease-out between native UIA targets (buttons, links, tabs, checkboxes, and form fields), bounce on click arrival with an expanding ripple, render a filled pearl-white + cyan-magenta holographic Mirage pointer matching the app icon, and fade out smoothly when a task completes.
- **Toggleable `"Sightline"` Name Tag Pill (`sightline/panel.py`):** Added a multiplayer-style `"Sightline"` badge next to the ghost cursor with an independent **Ghost cursor name tag** (`On` / `Off`, default `On`) toggle under **Settings → Advanced & API settings**.

## [v2.0.1] - 2026-12-30

### UI/UX Improvements
- **Structured, Plain-Language Settings Tooltips:** Redesigned all 18 `ⓘ` info tooltips in **Settings → Advanced & API settings**, **Prompt settings**, and **Local models** into clean `Title:` + per-option `Label: explanation` cards with bold headers, highlighted option labels, native rounded popups, and clear everyday wording.

## [v2.0.0] - 2026-12-30

### New Features
- **Rebranded to Sightline:** Renamed the app, Windows installer/portable executables (`Sightline-v2.0.0-Setup.exe`, `Sightline-v2.0.0-Portable.exe`), Python package (`sightline`), environment prefix (`SIGHTLINE_*`), and GitHub repository (`skyzea1/sightline`).
- **New Mirage Brand Identity:** Added the new multi-resolution holographic double-cursor Windows icon (`sightline/sightline.ico`) and refreshed hero banner (`launcher/logo.png`).

### Security
- **Seamless User Data & Encrypted Vault Migration:** On first launch, Sightline automatically migrates settings, chat history, local models, and Windows DPAPI-encrypted API keys from `%LOCALAPPDATA%\ZeroDive` to `%LOCALAPPDATA%\Sightline` (re-encrypting under Sightline's DPAPI entropy) and transparently maps legacy `ZERODIVE_*` environment variables to `SIGHTLINE_*`.

### Documentation & Tooling
- Preserved upstream MIT attribution to `ZeroTheGOAT/zero-dive` in `LICENSE` and `THIRD_PARTY_NOTICES.md` while updating all documentation, workflows, installer metadata, and test suites to `Sightline`.

## [v1.1.6] - 2026-12-30

### New Features
- **Click-through Virtual Ghost Cursor (UIA mode):** Renders a non-blocking, translucent glowing pointer + ripple ring + element highlight (`WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE`) whenever ZeroDive performs a background cursorless `click` or `type`, so you can see exactly where the agent acts without losing control of your mouse.
- **Settings toggle for Ghost Cursor:** Added **Show virtual cursor in UIA mode** (`On` / `Off`, default `On`) under **Settings → Advanced & API settings**.

### Security
- **Windows DPAPI Encrypted API Key Vault (`zerodive/secrets.py`):** All provider API keys (`*_API_KEY`, `*_TOKEN`, `*_SECRET`) are now encrypted at rest using Windows `CryptProtectData` tied to your Windows user profile (`%LOCALAPPDATA%\ZeroDive\secrets.dpapi`).
- **Seamless auto-migration:** Legacy plaintext API keys found in `.env` or `ZERODIVE_CUSTOM_PROVIDERS` are automatically migrated into the encrypted DPAPI vault on startup and stripped from `.env` (with optional `ZERODIVE_ENV_PLAINTEXT=1` dev override).
- **Universal secret redaction:** Active API keys and common key patterns (`sk-...`, `fw_...`, `gsk_...`, `AIza...`, `Bearer ...`) are automatically scrubbed from session JSONL logs, error messages, and saved chat histories.

### Documentation & Tooling
- **Clean GitHub Release Notes (`scripts/release_notes.py`):** Replaced repetitive Downloads/footer boilerplate with grouped changelog summaries and inline `### Checksums (SHA-256)` blocks in every release.
- **Full Documentation Overhaul:** Updated `README.md`, `DESIGN.md`, `THIRD_PARTY_NOTICES.md`, and added dedicated guides for [Background Multitasking](docs/MULTITASKING.md), [Prompt Caching & Compaction](docs/CACHING_AND_CONTEXT.md), [Telemetry Status Bar](docs/TELEMETRY.md), and [Security & Key Storage](docs/SECURITY.md).

## [v1.1.5] - 2026-12-30

### Performance & Caching
- **Universal Prompt-Caching Core (`zerodive/cache.py`):** Strictly append-only multi-turn conversation history, deterministic sorted-key JSON serialization, zero volatile prefix fields, and automatic deduplication of unchanged `Screen & controls` UIA trees.
- **Centralized `cache_adapter`:** Attaches protocol-specific cache hints per provider—`x-session-affinity` for Fireworks, `cache_control: {"type": "ephemeral"}` for Anthropic and OpenRouter Claude models, `prompt_cache_key` for OpenAI/Codex, and clean OpenAI-compatible payloads for DeepSeek, Gemini, Moonshot, Groq, Ollama, LM Studio, and Custom endpoints.
- **Universal Cache Telemetry Normalizer:** Extracts cached token counts from OpenAI/Fireworks `prompt_tokens_details`, DeepSeek `prompt_cache_hit_tokens`, Anthropic `cache_read_input_tokens`, Gemini `cachedContentTokenCount`, Moonshot `cached_tokens`, Codex `cachedInputTokens`, and Fireworks response headers.
- **Auto Model Context & 80% High-Water-Mark Batch Compaction:** Added `Auto (Follow model context)` as the default Chat memory setting with output headroom reservation and single-shot batch compaction at 80% usage.

### UI/UX Improvements
- **Minimize to System Tray on `×`:** Clicking the floating bar's `×` button now minimizes cleanly to the Windows system tray instead of exiting completely.

## [v1.1.4] - 2026-12-30

### New Features
- **True Background Multitasking:** Pinned target `HWND` and Chromium `TabItem` tracking with cached `IUIAutomationElement` references for background `ValuePattern.SetValue` (`type`) and `InvokePattern` (`click`) even when the browser is covered by another app.
- **Inactive Browser Tab Focus:** `focus "<title>"` searches open browser `TabItem`s and switches tabs in the background instead of failing with `no such window`.

### Bug Fixes
- Fixed false `"the user took the mouse or keyboard"` aborts and `Submit` hangs while multitasking in another application.
- Fixed status pill text clipping against the microphone icon with pixel-fitted ellipsis and clickable `"Paused · Click to resume"`.

## [v1.1.3] - 2026-12-30

### Bug Fixes
- Fixed click-to-edit and drag-to-select inside multi-line input in the floating prompt bar, plus `Up`/`Down` cursor navigation when screen reader support is enabled.

## [v1.1.2] - 2026-12-30

### Bug Fixes
- Fixed AssemblyAI TTS WAV payload (`container: "wav"`, `encoding: "pcm_s16le"`) and added streaming-safe WAV/PCM decoding across AssemblyAI, Speechmatics, and Deepgram.
- Replaced hardcoded thinking-effort lists with API-driven, model-aware reasoning levels and dynamic error learning.

## [v1.1.1] - 2026-12-30

### New Features
- Added persistent local Chat History (`%LOCALAPPDATA%\ZeroDive\chats\`) with **Settings → Chat history** viewer.

### Bug Fixes
- Fixed `"The window in front kept changing"` false positives caused by ZeroDive's own PIDs, removed slow YouTube `FindFirst(4)` UIA stalls, and added cursor snap-back grace windows.

## [v1.1.0] - 2026-12-30

### Performance & Caching
- Introduced `Keep mine (UIA + snap)` cursorless mode, lazy-spawned `Overlay` / `ControlReader` / `dxcam`, idle RAM trimming, and adaptive animation/polling timers.

## [v1.0.9] - 2026-12-30

### UI/UX Improvements
- Redesigned the telemetry footer pills and floating dark-charcoal below-panel popovers (**Session statistics**, **Token usage**, **Context used**) with hover-intent delays, click-to-pin, and `Esc` dismissal.

## [v1.0.8] - 2026-12-30

### New Features
- Added Inno Setup per-user Windows Installer (`ZeroDive-vX.Y.Z-Setup.exe`) alongside the standalone Portable EXE, versioned release filenames, and AST undefined-global CI safety tests.

## [v1.0.7] - 2026-12-30

### New Features
- Added Deepgram STT (`nova-3`, `nova-2`, `whisper-large`) and Deepgram Aura-2 Cloud TTS voices.

## [v1.0.6] - 2026-12-30

### New Features
- Added AssemblyAI and Speechmatics STT/TTS, Local Model RAM Manager (unload/delete Moonshine & Kokoro), built-in prompt viewer/editor, and Fireworks 6-level thinking effort support.

## [v1.0.0 – v1.0.5] - 2026-12-29

### New Features
- Initial audited fork of `ZeroTheGOAT/zero-dive`, standalone cloud-built Windows EXE with full GUI settings, system tray integration, and in-app GitHub Releases auto-updater.
