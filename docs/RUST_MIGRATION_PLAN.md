# Sightline Pure Rust Rewrite — Architecture & Migration Blueprint (`v3.0.0`)

> **Audience:** Execution blueprint for **Codex Astra (Max Reasoning)** or a senior Rust/Win32 systems engineer migrating `skyzea1/sightline` from Python/Tkinter/PyInstaller (`v2.0.7`) to a **100% Pure Rust native Windows desktop application (`v3.0.0`)**.
>
> **Golden Rule:** **Zero UX/UI regressions and zero user data loss.** Every visual surface, corner radius, color token, tooltip, telemetry popover, ghost cursor, window glow, provider, voice backend, encrypted vault format, and chat history JSON schema must preserve **1-for-1 parity** with Sightline `v2.0.7`.

---

## 1. Strategic Goals, Footprint Targets & Hard Non-Negotiables

### Target Performance & Footprint (Windows 10/11 x64)
| Metric | Python `v2.0.7` (`--onedir`) | Pure Rust `v3.0.0` Target |
|---|---|---|
| **Portable / Installed Binary Size** | ~65–95 MB | **10–18 MB** (single static-ish binary + optional ONNX DLL if bundled) |
| **Idle RAM (GUI + Tray, no local ML loaded)** | ~110–180 MB | **18–35 MB** |
| **Cold Startup to Visible Floating Pill** | ~1.5–2.5 s | **< 350 ms** |
| **Overlay Animation Framerate (Ghost Cursor + Window Glow)** | ~30–60 fps (subject to GIL) | **Locked 60–120 fps** (dedicated native Win32/Direct2D thread) |
| **Installer Type** | Inno Setup (`--onedir`) | Inno Setup (`Sightline-vX.Y.Z-Setup.exe`) + single-file `Sightline-vX.Y.Z-Portable.exe` |

### Hard Non-Negotiables
1. **NO WebView2 / Electron / Tauri v2:** Do **not** use WebView2 (`msedgewebview2.exe`), which spawns 4–6 Chromium helper processes and consumes 100–180 MB idle RAM on Windows—defeating the primary goal of low RAM.
   - **Required UI Stack:** **Slint** (`slint` crate with Skia/FemtoVG renderer and native Win32 frameless window hooks via `windows-rs` + `DwmSetWindowAttribute` rounded corners) OR pure **Direct2D + Win32** (`windows-rs`). **Slint** is the recommended default for clean declarative dark-mode layouts, crisp DPI scaling, custom rounded popovers, and fast iteration while keeping idle RAM at ~20–35 MB.
2. **NO Third-Party Opaque Automation Drivers (`cua-driver`, etc.):** Keep 100% of Windows automation (`UIA`, `PostMessageW`, `PrintWindow`, `DwmGetWindowAttribute`, `DPAPI`, overlays) written directly in auditable Rust using Microsoft's official `windows` (`windows-rs`) crate. Zero telemetry, zero hidden outbound calls.
3. **100% On-Disk Compatibility:** Rust `v3.0.0` must seamlessly read existing `%LOCALAPPDATA%\Sightline\` files (`secrets.dpapi`, `.env`, `window.json`, `.sightline.json`, `instructions.txt`, `chats/*.json`) and still support first-run auto-migration from legacy `%LOCALAPPDATA%\ZeroDive\`.
4. **Zero-Downtime Parallel Build:** Keep the existing Python `sightline/` package and Python tests completely untouched and passing throughout Milestones M0–M6. Only retire Python and swap the Windows release workflow in Milestone M7 once Rust passes 100% of the Parity Acceptance Matrix.
5. **Cloud-Only CI Builds & Versioning Policy:**
   - All Windows builds, `cargo test` suites, smoke tests (`--self-test`), Inno Setup packaging, `SHA256SUMS.txt`, and GitHub Releases run in GitHub Actions (`windows-latest`).
   - Enforce `VERSIONING.md`: tag regex `^v(0|[1-9][0-9]*)\.[0-9]\.[0-9]$` (unlimited major, max `9` on minor and patch; e.g., `v2.9.9 -> v3.0.0`, `v3.0.9 -> v3.1.0`).
6. **Preserve Upstream Attribution:** Keep `LICENSE` and `THIRD_PARTY_NOTICES.md` intact, preserving MIT attribution to `ZeroTheGOAT/zero-dive`.

---

## 2. Cargo Workspace & Crate Architecture

Create a Cargo workspace at the repository root (`Cargo.toml`) alongside the existing Python source during migration:

```text
Cargo.toml
crates/
├── sightline-types/      # Shared structs, Action AST, Scene/Control, Config keys, Telemetry, SemVer rollover
├── sightline-secrets/    # Windows DPAPI CryptProtectData/CryptUnprotectData vault + .env migration + log redaction
├── sightline-win/        # Win32 2-Cursor Zero-Steal engine (UIA STA reader, PrintWindow, PostMessageW, TabItem, Hotkeys, Tray)
├── sightline-overlay/    # Dedicated 60-120fps click-through Direct2D/GDI+ overlay (Mirage Ghost Cursor, Ripples, Window Glow, Marks)
├── sightline-llm/        # Reqwest streaming client, 12 providers + Codex + Custom, cache_adapter, normalizer, 80% compaction
├── sightline-script/     # Streaming line-by-line action DSL parser (all 44 verbs + aliases + CLI open arg splitter)
├── sightline-agent/      # Autonomous planning loop, 3-tier Runner, safety guard, chat persistence, interruptible waits
├── sightline-voice/      # cpal audio I/O, ort (ONNX) Silero VAD v6 + Moonshine STT + Kokoro TTS, Cloud STT/TTS + SAPI fallback
├── sightline-updater/    # GitHub Releases check, SHA-256 verification, /SILENT Inno Setup auto-launch, hidden portable swap
└── sightline-app/        # Slint GUI binary (Sightline.exe): Floating pill, Chat card, 18 Settings pages, Telemetry popovers
```

### Recommended Core Dependencies (`Cargo.toml` workspace)
| Concern | Crate(s) | Notes |
|---|---|---|
| Win32 / COM / UIA / DWM / DPAPI / Direct2D | `windows` (0.58+) | Official Microsoft bindings; zero C/C++ build headaches |
| Async & HTTP/WS | `tokio`, `reqwest` (`rustls-tls`, `stream`, `json`), `tokio-tungstenite` | No OpenSSL dependency; fast TLS + SSE streaming |
| Serialization | `serde`, `serde_json` | Deterministic key ordering (`BTreeMap` for tool/schema payloads!) |
| Local ONNX ML (VAD, Moonshine, Kokoro) | `ort` (ONNX Runtime), `tokenizers` or lightweight vocab loader, `rubato` | Load lazily ONLY when local STT/TTS is active; drop `Session` to free RAM immediately on unload |
| Audio I/O | `cpal`, `hound`, `symphonia` (MP3/OGG/WAV/PCM decode for cloud TTS) | Handles Deepgram/AssemblyAI/Speechmatics audio decoding |
| Image encoding (Vision JPEGs & diffs) | `image` (JPEG encode/resize) | Fast pure-Rust JPEG encoding for `PrintWindow` frames |
| GUI Shell | `slint` (with `backend-winit` / native Win32 handle integration) | Dark rounded surfaces, zero WebView2 RAM overhead |
| Crypto / Hashing / Regex | `sha2`, `base64`, `regex`, `uuid`, `shlex` | SHA-256 updater verification, redaction, `open` CLI splitting |

---

## 3. Detailed Subsystem Contracts (Parity with Python `v2.0.7`)

### 3.1 `sightline-secrets` — DPAPI Vault & Redaction (Reference: `sightline/secrets.py`)
- **Storage path:** `%LOCALAPPDATA%\Sightline\secrets.dpapi` (JSON object mapping `ENV_KEY -> "dpapi:<base64>"`).
- **DPAPI Entropy (CRITICAL for seamless upgrade from Python `v2.0.7`):**
  - Encrypt with primary entropy: `b"Sightline-API-Vault-v1"` and `CRYPTPROTECT_UI_FORBIDDEN (0x1)`, description `"Sightline API Key"`.
  - Decrypt tries `b"Sightline-API-Vault-v1"` first, then falls back transparently to `b"ZeroDive-API-Vault-v1"`.
- **Legacy migration:** On first startup, if `%LOCALAPPDATA%\Sightline` does not exist and `%LOCALAPPDATA%\ZeroDive` exists, copy settings/chats/vault into `%LOCALAPPDATA%\Sightline`. On every startup, scan `.env` for any secret key (`is_secret_key`), migrate it into `secrets.dpapi`, and strip plaintext secrets from `.env`.
- **Secret key classification:**
  - Exact set: `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `FIREWORKS_API_KEY`, `DEEPSEEK_API_KEY`, `OPENROUTER_API_KEY`, `GEMINI_API_KEY`, `MOONSHOT_API_KEY`, `GROQ_API_KEY`, `MISTRAL_API_KEY`, `ASSEMBLYAI_API_KEY`, `SPEECHMATICS_API_KEY`, `DEEPGRAM_API_KEY`, `SIGHTLINE_API_KEY`, `ZERODIVE_API_KEY`, `CODEX_API_KEY`, plus any key ending in `_API_KEY`, `_SECRET`, `_TOKEN`, `_AUTH_KEY`.
  - Explicit non-secret exclusions: `SIGHTLINE_USE_SYSTEM_KEYS`, `SIGHTLINE_BASE_URL`, `SIGHTLINE_CACHE_MODE`, `SIGHTLINE_MEMORY`, `SIGHTLINE_VISION`, `SIGHTLINE_PROMPT`, `SIGHTLINE_CURSOR_MODE`, `SIGHTLINE_GHOST_CURSOR`, `SIGHTLINE_GHOST_LABEL`, `SIGHTLINE_WINDOW_GLOW`, `ZERODIVE_USE_SYSTEM_KEYS`.
- **Universal Redaction:** Redact active secret values + regexes (`sk-...`, `fw_...`, `gsk_...`, `AIza...`, `Bearer ...`, `x-api-key/api_key/authorization/token/secret=...`) from all logs, chat exports, and crash traces.

### 3.2 `sightline-win` — True 2-Cursor Zero-Steal Engine (Reference: `sightline/bg_win.py`, `sightline/eyes.py`, `sightline/win32.py`, `sightline/runner.py`)

#### A. Isolated UIA Control Reader
- Run UIA (`CoInitializeEx(COINIT_MULTITHREADED)` or dedicated STA worker thread with timeout watchdog so a hung target app can never freeze Sightline).
- Use `IUIAutomationCacheRequest` to batch-fetch `ControlType`, `Name`, `BoundingRectangle`, `IsOffscreen`, `IsEnabled`, `HasKeyboardFocus`, `AutomationId`, `RuntimeId`, `Value`, `ToggleState`, `SelectionItemIsSelected`, `ExpandCollapseState`, `RangeValue` in a single cross-process COM walk.
- Cache the last 6 windows' `RuntimeId -> IUIAutomationElement` maps for O(1) background actions:
  - `invoke_control`: `InvokePattern (10000)` -> `TogglePattern (10015)` -> `SelectionItemPattern (10010)` -> `ExpandCollapsePattern (10005)` -> `LegacyIAccessiblePattern (10018).DoDefaultAction()`.
  - `set_value`: `ValuePattern (10002).SetValue(text)` -> `LegacyIAccessiblePattern (10018).SetValue(text)`.
  - `set_range`: `RangeValuePattern (10003).SetValue(min + (max - min) * clamp(fraction, 0.0, 1.0))` for sliders (YouTube volume, seek bars, settings sliders).
- **Chromium Background Tab Focus:** In `focus "<title>"`, if no top-level window matches, inspect open Chromium/Edge/Brave windows' `TabItem` UIA elements and invoke/select the matching inactive tab directly without re-opening URLs.

#### B. Per-Window Background Vision (`PrintWindow`)
- When a task has a `pinned_hwnd`, capture THAT window directly via `PrintWindow(hwnd, hdc, PW_RENDERFULLCONTENT /* 0x2 */)` so Sightline sees covered background windows accurately even while the user works in another app on top.
- Map vision pixel coordinates relative to `DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS)` (fallback `GetWindowRect`).
- Handle edge cases cleanly:
  - Minimized (`IsIconic(hwnd)`): return clean warning `"The pinned window is minimized. Restore it so Sightline can click in the background."` (do NOT force-restore over the user).
  - All-black / blank DRM/DirectX frame (`max_pixel == 0`): gracefully fall back to `BitBlt` / desktop crop only when the window is unobstructed.

#### C. Tier-2 Background Win32 Input (`PostMessageW`)
Resolve deepest child window at `(screen_x, screen_y)` via recursive `ScreenToClient` + `ChildWindowFromPointEx(CWP_SKIPINVISIBLE | CWP_SKIPTRANSPARENT)`:
- `post_hover(hwnd, x, y)`: `WM_MOUSEMOVE` (wakes up hover-only web/video controls like YouTube player controls).
- `post_click(hwnd, x, y, button, count)`: `WM_MOUSEMOVE` -> 25 ms hover wake-up pause -> `WM_LBUTTONDOWN`/`UP` (or `WM_LBUTTONDBLCLK`, `WM_RBUTTONDOWN`/`UP`, `WM_MBUTTONDOWN`/`UP`).
- `post_scroll(hwnd, x, y, dx, dy)`: `WM_MOUSEWHEEL` (`WHEEL_DELTA = 120 * dy`) / `WM_MOUSEHWHEEL`.
- `post_scroll_edge(hwnd, x, y, edge)`: `WM_VSCROLL` (`SB_TOP=6` / `SB_BOTTOM=7`) + large `WM_MOUSEWHEEL` (`±24`) + `WM_KEYDOWN`/`WM_KEYUP` (`VK_HOME=0x24` / `VK_END=0x23`).
- `post_drag(hwnd, x1, y1, x2, y2, steps=8)`: `WM_MOUSEMOVE` -> 20 ms -> `WM_LBUTTONDOWN(MK_LBUTTON)` -> interpolated `WM_MOUSEMOVE(MK_LBUTTON)` (12 ms step) -> `WM_LBUTTONUP`.
- `post_key(hwnd, combo)`: background `WM_KEYDOWN`/`WM_KEYUP` (`esc`, `enter`, `tab`, `space`, `arrows`, `alt+left` via `WM_APPCOMMAND`, `ctrl+a` via `EM_SETSEL(0,-1)`), returning `background_key_chord_unavailable` for foreground-only chords.
- `post_type(hwnd, text, opt_xy)`: optional click at `opt_xy`, then `WM_KEYDOWN`/`WM_KEYUP` for `\n` (`VK_RETURN`) and `\t` (`VK_TAB`), `WM_CHAR` (`<= 0xFFFF`) / `WM_UNICHAR` (`> 0xFFFF`).

#### D. Mouse Cursor Modes (`SIGHTLINE_CURSOR_MODE`)
1. `dual` *(Default — `"Dual cursor (Strict)"`)*: **Strictly forbidden** from calling `SetCursorPos`, `SendInput`, or `SetForegroundWindow`, and **never** pauses/aborts with `"the user took the mouse or keyboard"` or `"The window in front kept changing"`. Runs Tier 1 (UIA) -> Tier 2 (`PostMessageW`). If both fail on a stubborn app, pauses that step with `background_unavailable` and displays a clickable `"Needs focus · Click to allow"` pill notice.
2. `keep` (`"Keep mine (UIA + PostMessage + snap)"`): Tries Tier 1 -> Tier 2; only falls back to fast visual click + instant cursor snap-back when both fail and the user is idle.
3. `snap` (`"Snap-back only"`): Always clicks visually and snaps the pointer right back.
4. `glide` (`"Normal"`): Visibly glides the real mouse cursor across the screen.

#### E. Launching Apps & CLI Arguments (`do_open`)
- Parse launch strings with `shlex`-style splitting (`split_launch_command`), stripping balanced quotes so `open "chrome --guest https://www.youtube.com"` resolves `chrome` (via PATH, common browser install paths, or Start Menu AppsFolder) and launches with `["--guest", "https://www.youtube.com"]`.
- When flags include `--guest`, `--incognito`, `--inprivate`, `--new-window`, or task mentions `guest`/`incognito`/`private`/`new`, never hijack an already-open normal browser window.
- Pin the newly opened/focused `HWND` immediately and trigger the **Window Glow Overlay**.

#### F. System Integration
- **Global Hotkeys:** `Ctrl+Alt+G` (toggle mic), `Ctrl+Alt+Shift+G` (focus typing bar), and **`Shift+Esc`** to emergency-stop when unfocused (plain `Esc` only stops when Sightline's own window is focused, preventing collisions while multitasking).
- **Single Instance:** Named Win32 mutex (`Local\SightlineSingleInstance`); launching a second instance restores/shows the existing window from tray and exits `0`.
- **System Tray:** `Shell_NotifyIconW` with Mirage icon (`sightline/sightline.ico`), left-click toggles bar visibility, right-click menu: `Show / Hide Sightline`, `Settings`, `New chat`, `Quit Sightline`. Clicking the floating bar's `×` button **always minimizes to tray** (never exits).

---

### 3.3 `sightline-overlay` — Dedicated 60–120fps Click-Through Native Overlay (Reference: `sightline/overlay.py`, `docs/UI_GUIDELINES.md`)

Run a single full-virtual-screen transparent layered window (`WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST`) on its own high-priority thread using Direct2D (or GDI+ `UpdateLayeredWindow`):
- **Mandatory Capture Exclusion:** Call `SetWindowDisplayAffinity(overlay_hwnd, WDA_EXCLUDEFROMCAPTURE /* 0x11 */)` immediately after creation so Sightline's own overlays NEVER pollute screenshots.
- **Zero Idle CPU:** Sleep on an event channel when no animations/glow/marks are active; wake at 60–120 Hz (`~8–16 ms` frame tick) only while gliding, rippling, fading, or pulsing.

Render these exact visual layers (strict parity with `docs/UI_GUIDELINES.md` §4–5):
1. **Controlled Window Glow Border (`SIGHTLINE_WINDOW_GLOW`, default `On`) & Z-Order Occlusion:**
   - Render Window Glow on a dedicated non-topmost overlay positioned right above `pinned_hwnd` in native Z-order (`GetWindow(GW_HWNDPREV)` + `SetWindowPos(..., SWP_NOACTIVATE)`) so it naturally tucks behind foreground apps (like TaskSlinger) while framing visible edges; check `WindowFromPoint` for Ghost Cursor occlusion; keep glow cadence <= 4 fps so `dwm.exe` GPU stays < 3%.
   - Tracks `DwmGetWindowAttribute(pinned_hwnd, DWMWA_EXTENDED_FRAME_BOUNDS)` every frame; hides automatically if minimized/closed/hidden or when `ghost_done()` fires.
   - Smooth breathing sine pulse (`0.55 + 0.45 * sin(t * 2.8)`) blending **cyan (`#38BDF8`) ↔ violet (`#A78BFA`)** via 3 concentric rounded strokes (`radius = 10dp`: outer soft 6dp halo, mid 3dp glow, inner crisp 1.4dp highlight).
2. **Single Stylized Mirage Virtual Ghost Cursor (`SIGHTLINE_GHOST_CURSOR`, default `On`):**
   - **Render ONLY Sightline's single glowing translucent violet/cyan pointer** (NEVER draw a plain white standard Windows arrow, NEVER draw an offset second arrow!).
   - Exact polygon vertices (scaled by DPI `u` and click-bounce `scale`, anchored precisely at `(gx, gy)` click hotspot):
     `[(0, 0), (0, 19.5), (5.2, 15.0), (9.4, 22.5), (12.4, 21.0), (8.4, 13.5), (14.8, 13.0)]`.
   - Click accent colors: click = `#38BDF8` / body `#C084FC` / rim `#F472B6`; type = `#A78BFA` / body `#818CF8` / rim `#38BDF8`.
   - Cubic ease-out glide (`0.11s–0.28s` proportional to distance), gentle click bounce (`0.18s`), and smooth fadeout on `ghost_done()`.
3. **Concentric Click Ripples & Target Rounded Highlight:**
   - Upon arrival at `(gx, gy)`, draw rounded target box outline (`stroke_round`) + 2 concentric expanding cyan/blue glowing rings centered precisely at `(gx, gy)`.
4. **Rounded `"Sightline"` Name Badge (`SIGHTLINE_GHOST_LABEL`, default `On`):**
   - Positioned at `(gx + 16*u, gy + 20*u)` with zero overlap on cursor polygon.
   - Full pill (`radius = bh / 2`), dark translucent fill `#141822` (alpha `230 / 255` = 90%), outer soft accent glow + crisp 1.4dp accent border (`#38BDF8` / `#A78BFA`), bold `#FFFFFF` text.
5. **Screen Annotations (`mark` / `draw` / `write`):** Arrows, circles, rounded highlights, numbered callouts, and labels.

---

### 3.4 `sightline-llm` — Multi-Provider Streaming, Universal Caching & 80% Compaction (Reference: `sightline/models.py`, `sightline/cache.py`, `sightline/codex.py`)

#### Built-in LLM Providers (Exact Base URLs & Env Keys)
| Provider ID | Display Title | Base URL | Secret Key | Default Model |
|---|---|---|---|---|
| `deepseek` | DeepSeek | `https://api.deepseek.com` | `DEEPSEEK_API_KEY` | `deepseek-flash` |
| `openrouter` | OpenRouter | `https://openrouter.ai/api/v1` | `OPENROUTER_API_KEY` | `deepseek/deepseek-v4.1-flash-1214` |
| `openai` | OpenAI | `https://api.openai.com/v1` | `OPENAI_API_KEY` | `gpt-6-luna` |
| `codex` | ChatGPT (via Codex) | Codex OAuth / app-server | *(OAuth token)* | `default` |
| `anthropic` | Anthropic | `https://api.anthropic.com/v1` | `ANTHROPIC_API_KEY` | `claude-haiku-5-5` |
| `gemini` | Google Gemini | `https://generativelanguage.googleapis.com/v1beta/openai` | `GEMINI_API_KEY` | `gemini-3.5-flash-lite` |
| `moonshot` | Moonshot (Kimi) | `https://api.moonshot.ai/v1` | `MOONSHOT_API_KEY` | `kimi-k3.2-flash` |
| `fireworks` | Fireworks | `https://api.fireworks.ai/inference/v1` | `FIREWORKS_API_KEY` | *(fetched from `/models`)* |
| `groq` | Groq | `https://api.groq.com/openai/v1` | `GROQ_API_KEY` | *(fetched from `/models`)* |
| `ollama` | Ollama | `http://127.0.0.1:11434/v1` | *(none)* | *(local `/models`)* |
| `lmstudio` | LM Studio | `http://127.0.0.1:1234/v1` | *(none)* | *(local `/models`)* |
| `custom` | Other address | `SIGHTLINE_BASE_URL` / `SIGHTLINE_CUSTOM_PROVIDERS` | `SIGHTLINE_API_KEY` | *(user-defined)* |

- **Model Discovery & Model-Aware Reasoning Efforts:** Query `/models` dynamically (supporting Fireworks' `accounts/fireworks/models/...` display titles, context length extraction from `context_length` / `max_model_len` / `num_ctx`, and `supported_efforts`), with exact fallback logic from `models.levels_of(provider, model)` (`none`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max`).
- **Universal Prompt-Caching Core (90–95%+ Hit Rate):**
  1. **Strictly append-only history:** System prompt and all prior turns remain byte-for-byte identical across steps; zero timestamps/counters/active-window titles inside the system prompt (volatile state goes ONLY in the latest user message).
  2. **Deterministic JSON serialization:** Use `BTreeMap` for object keys so identical payloads always serialize identically.
  3. **Screen deduplication & UIA Delta Encoding (95%+ cache hit target):** When `Screen & controls` has not changed or >=70% of control lines match the previous step on the same window, emit a compact delta (`[Screen delta — N unchanged controls omitted]`) and keep `HIGH_WATER_RATIO = 0.88` and no new image is attached, emit `[Screen & controls unchanged from previous step — refer to the last observation above]` instead of resending bulky UIA trees.
  4. **Centralized `cache_adapter` at HTTP boundary:**
     - **Fireworks:** HTTP header `x-session-affinity: sightline-<session_uuid>` (rotated ONLY on New Chat / reset). Never inject `cache_control`.
     - **Anthropic:** `cache_control: {"type": "ephemeral"}` on system block + penultimate message (`msgs[-2]`).
     - **OpenRouter:** `cache_control: {"type": "ephemeral"}` **only** when model starts with `anthropic/`; clean payload otherwise.
     - **OpenAI / Codex:** `prompt_cache_key: "sightline-<session_uuid>"` where supported.
     - **DeepSeek, Google Gemini, Moonshot, Groq:** Clean standard payloads (automatic prefix caching).
     - **Custom / Ollama / LM Studio:** Clean OpenAI-compatible by default (`cache_mode: "clean"`), configurable per custom provider (`"auto" | "clean" | "anthropic" | "fireworks"`).
  5. **Universal Cached-Token Normalizer:** Extract cached input tokens in priority order from:
     - `usage.prompt_tokens_details.cached_tokens`
     - `usage.prompt_cache_hit_tokens` (DeepSeek)
     - `usage.cache_read_input_tokens` (Anthropic)
     - `usage.cachedContentTokenCount` & `usage.usageMetadata.cachedContentTokenCount` (Gemini)
     - `usage.cached_tokens` (Moonshot/custom)
     - `usage.cachedInputTokens` (Codex)
     - HTTP response header `fireworks-cached-prompt-tokens` (case-insensitive fallback)
  6. **Auto Context Window & 80% High-Water-Mark Batch Compaction:**
     - Default `SIGHTLINE_MEMORY=auto`: dynamically follows selected model's `context_length` with output headroom `min(16384, max_context * 0.1)`. Manual overrides (`64k`, `128k`, `200k`, `450k`, custom) remain supported.
     - Never drop turns below `80%` of effective budget. At `>= 80%`, run one batch compaction summarizing older turns into `<compacted_history>...</compacted_history>`, preserving the system prompt and the most recent 5 turns verbatim, emit `"Compacted history: X -> Y tok"`, and immediately resume strictly append-only mode.

---

### 3.5 `sightline-script` & `sightline-agent` — Streaming Action DSL & Execution Loop (Reference: `sightline/script.py`, `sightline/agent.py`, `sightline/runner.py`)
- **Streaming line execution:** As SSE tokens arrive from the LLM, parse and execute each complete action line immediately without waiting for the full completion.
- **Exact Verb Set (44 verbs + aliases):** `open`, `focus`, `close`, `minimize`, `maximize`, `click`, `doubleclick`, `rightclick`, `type`, `press`, `scroll` (including `scroll top`/`bottom`/`to "words"`), `drag`, `turn`, `hover`, `wait` (`wait <N>` interruptible in `100ms` chunks, `wait "text" <timeout>`, `wait download`, `wait finish`), `expect`, `mark`, `draw`, `write`, `erase`, `undo`, `look`, `goal`, `say`, `ask`, `ignore`, `done`, `catch`, `aim`, `hold`, `set`, `watch`, `read`, `steer`, `think`, `arrange`, `slide`, `pairs`, `follow`, `rhythm`, `play`, `files`, `show`, `todo`, `finished`.
- **Safety Guard & Confirmations:** Prompt cleanly before risky actions (payments, destructive deletes, password/sensitive submits, running arbitrary executables) without ever hiding the confirmation card behind a pause state.
- **Persistent Chat History:** Save/load under `%LOCALAPPDATA%\Sightline\chats\<YYYYMMDD-HHMMSS>.json` using the exact JSON schema:
  ```json
  {
    "id": "20261230-154935",
    "title": "...",
    "updated": "2026-12-30 15:53",
    "ts": 1798617221.33,
    "said": [["you", "..."], ["step", "..."], ["sightline", "..."], ["bad", "..."]],
    "turns": [{"task": "...", "status": "done|stopped|failed", "answer": "...", "did": ["..."]}],
    "stats": {
      "turns": 0, "steps": 0, "llm_ms": 0.0, "ttft_sum": 0.0, "ttft_n": 0,
      "tokens_in": 0, "tokens_cached": 0, "tokens_out": 0, "last_in": 0,
      "sys_tok": 0, "screen_tok": 0, "chat_tok": 0, "ctx_max": 131072
    }
  }
  ```

---

### 3.6 `sightline-voice` — Local ONNX & Multi-Cloud STT/TTS (Reference: `sightline/voice.py`, `sightline/natural.py`)
- **Capture & VAD:** `cpal` 16 kHz mono PCM (32 ms / 512-sample blocks) gated by bundled `silero_vad_v6.onnx` via `ort` (silence never leaves the PC!).
- **STT Providers (`SPEECH`):**
  1. `openrouter` (`wss://openrouter.ai/api/alpha/realtime?model=...`)
  2. `mistral` (`https://api.mistral.ai/v1`)
  3. `openai` (`https://api.openai.com/v1`)
  4. `groq` (`https://api.groq.com/openai/v1`)
  5. `assemblyai` (`https://sync.assemblyai.com/transcribe`)
  6. `speechmatics` (`https://eu1.asr.api.speechmatics.com/v2`)
  7. `deepgram` (`https://api.deepgram.com/v1`)
  8. `pc` (`pc:moonshine-tiny` — on-demand download from HuggingFace ONNX repo into `%LOCALAPPDATA%\Sightline\models\`, inference via `ort`)
- **TTS Providers:**
  1. **Built-in (`system`):** Windows SAPI (`ISpVoice` via COM/WinRT) — 0 MB extra RAM.
  2. **Local Kokoro (`ort`):** 8 voices (`af_heart`, `af_bella`, `af_nicole`, `bf_emma`, `am_michael`, `am_fenrir`, `am_puck`, `bm_george`, 24 kHz) + full text verbalizer (`natural.rs`: currency, clock times, ordinals, years, URLs, symbols).
  3. **Cloud TTS:** AssemblyAI (`https://tts.us.assemblyai.com/v1/speech`), Speechmatics (`https://preview.tts.speechmatics.com/generate/{vid}`), Deepgram Aura-2 (`https://api.deepgram.com/v1/speak`), OpenAI TTS.
- **Explicit RAM Management (Critical):** Never load Moonshine or Kokoro at startup if cloud/built-in is selected. Provide instant **Unload from RAM** (drops `ort::Session` + calls `SetProcessWorkingSetSize(-1, -1)`) and **Delete files from disk** actions in Settings -> Local models (STT & TTS).

---

### 3.7 `sightline-updater` — Silent GUI Progress Updater (Reference: `sightline/updater.py`, `installer/Sightline.iss`)
- Query `https://api.github.com/repos/skyzea1/sightline/releases/latest`.
- Validate asset URLs strictly start with `https://github.com/skyzea1/sightline/releases/download/`.
- Verify SHA-256 against `SHA256SUMS.txt` before applying anything; reject on mismatch or missing checksums.
- Report streaming download percentage (`0.0..1.0`) to the in-app rounded progress bar in Settings -> Updates.
- **Zero black console popups (NEVER `cmd.exe` or `timeout /t`!):**
  - **Installed build (`unins000.exe` present):** Download `Sightline-vX.Y.Z-Setup.exe` to `%TEMP%` and launch with `/SILENT /CLOSEAPPLICATIONS /FORCECLOSEAPPLICATIONS`; `installer/Sightline.iss` uses `Check: WizardSilent` to **automatically reopen Sightline** once the clean Inno Setup progress bar completes.
  - **Portable build:** Swap `.new` -> `.exe` via a tiny completely hidden helper (`CREATE_NO_WINDOW` only, `Wait-Process -Id <pid>`, `Move-Item -Force`, `Start-Process`) with zero terminal flash.

---

## 4. 1-for-1 UI/UX Parity Contract (Strict Compliance with `docs/UI_GUIDELINES.md`)

Codex Astra **must** replicate Sightline's exact visual identity—do not invent new color schemes, sharp corners, or rearranged menus.

### Color & Geometry Tokens
- **Main Card / Pill Surface:** `#585858`, hover plate `#6a6a6a`.
- **Elevated Popup / Tooltip / Telemetry Card Surface:** `#242426` (`rgba(36, 36, 38, 0.96)`), `1px` border `#404044`, internal divider `#36363a`, `12px` border radius.
- **Text:** Primary `#FFFFFF` / `#F3F4F6`, Secondary `#D4D6DC` / `#9CA3AF`, Error/Alert `#FFB27A`, Accent `#92C7F9` (`BLUE`) / `#A78BFA` (Violet) / `#38BDF8` (Cyan).
- **Radii:** Floating prompt bar = full pill (`height / 2`), Settings/Chat card = `14px`, Popovers & `ⓘ` tooltips = `12px`, Footer pills & Ghost cursor badge = full pill (`height / 2`), Progress bar = full pill (`6px` tall).

### Screens & Interactive Components to Replicate Verbatim
1. **Floating Top-Center Pill Bar:**
   - Default width `300dp`, resizable card width `330dp–680dp` (persisted in `window.json`), height `36dp` expanding smoothly up to `6` lines when typing long prompts (full click-to-place cursor and Up/Down navigation inside multi-line editor!).
   - Right-side icon buttons: `[Stop]` (contextual), `[Mic]`, `[Speaker]`, `[Settings gear]`.
   - Hover top-right circular `×` button: **Hide to tray** (never quits).
   - Dynamic width / clean ellipsis on status messages (e.g., `"Paused · Click to resume"`, `"Needs focus · Click to allow"`) so status text never collides with the mic icon.
2. **Expandable Chat Card (below bar):**
   - Shows live subtasks, step timeline (`+`, `~`, `x`), compaction notes, answers, and inline safety confirmation buttons.
3. **Settings Menu & All Subpages (Exact Order):**
   - Main menu: `Provider`, `Model` (+ reasoning effort), `Transcription` + `Model`, `Voice`, `Turn the mic off when quiet`, `Subtitles when I ask something`, `Screen reader support`, `Advanced & API settings`, `Check for updates` (with in-app rounded progress bar), `Microphone`, `Speak the answers`, `Show/Hide the chat`, `New chat`, `Chat history`, `Move back to the top centre`, `Close Sightline`.
   - `Advanced & API settings`: `Vision screenshots`, `Instruction prompt` (Full/Compact + custom prompt editor + reset), `Chat memory` (`Auto (Follow model context)` default + `64k`/`128k`/`200k`/`450k`/custom), `Free fallback models`, `Adaptive vision FPS`, `Idle screen sampling`, `Use PC system keys`, `Custom endpoint URL`, `Custom endpoint API key`, `Custom cache mode`, `Local models (STT & TTS)` (unload RAM / delete disk / trim RAM), `Mouse cursor` (`Dual cursor (Strict)` default / `Keep mine` / `Snap-back only` / `Normal`), `Show virtual cursor in UIA mode`, `Ghost cursor name tag`, `Glow controlled window`, `Show session stats`, `Open data folder`.
   - Every `ⓘ` tooltip uses the structured plain-language format (`Title:\nOption: explanation`) inside a `12px`-rounded `#242426` card with bold title, `#36363a` divider, and `#92C7F9` option labels.
4. **Bottom Telemetry Status Bar & 3 Below-Panel Popovers:**
   - Proper vertical layout so `"Move back to the top centre"` / `"Close Sightline"` is NEVER clipped or overlapped by the footer; subtle `1px` top separator `rgba(255, 255, 255, 0.08)` blending into the bottom corners.
   - **3 interactive footer pills:**
     1. Left: `[Gauge] {turns}t {steps}s · {tps} tok/s`
     2. Center: `[Stack] {total} tok · {pct}%`
     3. Right: `[Ring] {pct}%`
   - **3 floating popover cards opening `6–8px` BELOW the panel** (clamped horizontally: Left aligned left, Center centered, Right aligned right; flips above ONLY if insufficient vertical screen space below):
     1. **Session statistics:** Header + `LLM time`, `Avg time to first token (TTFT)`, `Tokens per second (TPS)` (tabular numerals).
     2. **Token usage:** Header + `Cache hit`, `Uncached input`, `Cached input`, `Output`.
     3. **Context used:** Header (`{pct}% of context used` | `~{used} / {max}`), slim multi-segment rounded bar (Gray `#9CA3AF` System prompt, Purple `#A78BFA` Screen & controls, Blue `#3B82F6` Chat & memory), and matching `8x8` legend rows.
   - **Hover intent & click-to-pin:** `120–150ms` hover-open delay, `180–220ms` hover-close grace period (moving from pill down into card keeps it open), `0ms` instant switch across pills when one is already open, click pill to pin/unpin, click outside or `Esc` to dismiss.

---

## 5. Phased Execution Roadmap for Codex Astra (Zero Downtime)

Execute strictly in order. **Every milestone must pass `cargo test --workspace` AND keep existing Python `pytest` green in CI before moving to the next milestone.**

| Milestone | Crates Built | Exit Criteria / Verification |
|---|---|---|
| **M0 — Workspace & Rust CI** | `Cargo.toml`, `.github/workflows/rust-ci.yml` | Cargo workspace compiles on `windows-latest`; `cargo test --workspace` runs on push/PR alongside existing Python tests. |
| **M1 — Types, Secrets & Script DSL** | `sightline-types`, `sightline-secrets`, `sightline-script` | DPAPI encrypt/decrypt round-trip (including legacy `ZeroDive-API-Vault-v1` fallback), `.env` migration + redaction tests, all 44 script verbs + aliases + `split_launch_command` + SemVer rollover tests pass. |
| **M2 — Win32 2-Cursor Engine** | `sightline-win` | UIA STA reader + `Invoke`/`Value`/`RangeValue` patterns, `PrintWindow(PW_RENDERFULLCONTENT)`, all `PostMessageW` actions (`click`/`hover`/`scroll`/`scroll_edge`/`drag`/`type`), Chromium `TabItem` focus, hotkeys, tray, and Strict zero-steal unit tests pass. |
| **M3 — Native 60fps Overlay** | `sightline-overlay` | Click-through `WDA_EXCLUDEFROMCAPTURE` layered window rendering ONLY the single stylized Mirage pointer + ripples + rounded `#141822`/`#38BDF8` badge + pulsing cyan-to-violet Window Glow border + marks. Visual & state tests pass. |
| **M4 — LLM, Caching & Agent** | `sightline-llm`, `sightline-agent` | All 12 providers + Codex + multi-custom config, byte-stable append-only prefix, `cache_adapter` per-provider wire tests, universal cached-token normalizer (all 6 fields + header), `Auto` context + 80% batch compaction, interruptible numeric `wait`, safety confirmations, and `chats/*.json` round-trip compatibility tests pass. |
| **M5 — Voice & Local ONNX** | `sightline-voice` | `cpal` capture + Silero VAD v6 (`ort`), Moonshine-Tiny STT (`ort`), Kokoro TTS (`ort` + `natural.rs` verbalizer), AssemblyAI/Speechmatics/Deepgram/OpenAI/Mistral/Groq/OpenRouter STT & TTS, SAPI fallback, and verified RAM drop on unload. |
| **M6 — Slint 1-for-1 UI & Updater** | `sightline-updater`, `sightline-app` | Complete Slint GUI matching every token/screen/popover/tooltip in `docs/UI_GUIDELINES.md`, `--self-test <out>` CLI flag, silent `/SILENT` Inno Setup + hidden portable updater, manual/automated parity check on Windows 11. |
| **M7 — `v3.0.0` Cutover & Python Retirement** | `.github/workflows/release-windows.yml`, `installer/Sightline.iss`, docs | `Sightline-v3.0.0-Setup.exe` & `Sightline-v3.0.0-Portable.exe` built in GitHub Actions from Rust (`--release`, LTO + strip), verified `< 20 MB` EXE, `< 40 MB` idle RAM, `< 500 ms` startup, `--self-test` green, zero regressions against legacy `%LOCALAPPDATA%\Sightline\` user data; archive/remove Python packaging. |

---

## 6. Parity Acceptance & Verification Matrix

Before M7 ships `v3.0.0`, every capability tested by Python's 69 unit tests (`tests/test_gui_settings.py`, `tests/test_models.py`, `tests/test_chat.py`, `tests/test_permission.py`) must have a passing Rust `cargo test` equivalent:

1. **Security & Secrets:** DPAPI encrypt/decrypt with `Sightline-API-Vault-v1` + legacy `ZeroDive-API-Vault-v1` fallback; automatic `.env` plaintext migration & stripping; universal secret redaction in logs/JSON.
2. **Versioning & Updater:** `is_valid_version` & `next_version` (`v0.9.9 -> v1.0.0`, `v2.9.9 -> v3.0.0`, `v9.9.9 -> v10.0.0`); GitHub URL pinning; SHA-256 verification & mismatch rejection; installed vs portable detection; `/SILENT /CLOSEAPPLICATIONS /FORCECLOSEAPPLICATIONS` for Setup; zero `cmd.exe`/`timeout` calls for Portable; `Check: WizardSilent` auto-relaunch in `installer/Sightline.iss`.
3. **Universal Caching & Context:** Byte-identical prefix across turns; `cache_adapter` outputs (`x-session-affinity` for Fireworks, `cache_control` for Anthropic & OpenRouter `anthropic/*` ONLY, `prompt_cache_key` for OpenAI/Codex, clean payloads for DeepSeek/Gemini/Moonshot/Groq/Ollama/LM Studio/Custom); cached-token extraction across all 6 JSON fields + `fireworks-cached-prompt-tokens` header; `Auto` context + headroom calculation; 80% high-water-mark batch compaction (zero mutation below 80%).
4. **True 2-Cursor Multitasking:** Pinned `HWND` + Chromium `TabItem` focus; `PrintWindow(PW_RENDERFULLCONTENT)` coordinate mapping & blank-frame fallback; Tier 1 UIA (`Invoke`, `SetValue`, `RangeValue` sliders) + Tier 2 `PostMessageW` (`click`, `hover`, `scroll`, `scroll_edge` top/bottom, `drag`, `type`) while simulated user mouse/keyboard is active — asserting **zero** `SetCursorPos`, `SendInput`, `SetForegroundWindow`, `"user took the mouse"`, or `"window in front kept changing"` failures in Strict mode; `split_launch_command` for `open "chrome --guest <url>"`; interruptible numeric `wait <N>`.
5. **UI/UX Consistency:** All settings tooltips follow `Title:\nOption: description`; telemetry popover alignment & below-panel placement + screen-edge flip; hover delays & click-to-pin; `×` minimizes to tray; single stylized Mirage cursor (zero white Windows arrow, zero duplicate offset arrow); rounded `#141822`/`#38BDF8` badge; pulsing cyan-to-violet Window Glow with `WDA_EXCLUDEFROMCAPTURE`.
6. **Binary & Smoke Verification:** `Sightline.exe --self-test <path>` exits `0` in headless CI, confirms bundled assets (`silero_vad_v6.onnx`, `sightline.ico`, `skills/*.game.json`), and reports frozen Rust version.

---

## 7. Ready-to-Paste Kickoff Prompt for Codex Astra (Max Reasoning)

> Copy and paste the prompt below to start **Codex Astra** on the migration:

```markdown
You are executing the Pure Rust migration of `skyzea1/sightline` (`v2.0.7` -> `v3.0.0`) on Windows x64.

Read `docs/RUST_MIGRATION_PLAN.md`, `docs/UI_GUIDELINES.md`, `VERSIONING.md`, and `docs/SECURITY.md` in full before writing any code.

### Strict Rules
1. Follow `docs/RUST_MIGRATION_PLAN.md` milestone-by-milestone starting with **M0 + M1** (`Cargo.toml` workspace, `.github/workflows/rust-ci.yml`, `crates/sightline-types`, `crates/sightline-secrets`, and `crates/sightline-script`), then pause and report passing CI results before proceeding to M2.
2. **Zero WebView2 / Tauri.** Use **Slint** + `windows-rs` for native low-RAM Windows UI and overlays.
3. **100% UI/UX & on-disk parity:** Do not redesign any UI element, color token, corner radius, tooltip format, telemetry popover, Mirage ghost cursor, or Window Glow border. Maintain 100% read/write compatibility with `%LOCALAPPDATA%\Sightline\` (`secrets.dpapi` with `Sightline-API-Vault-v1` + `ZeroDive-API-Vault-v1` fallback, `.env`, `window.json`, `chats/*.json`).
4. **Do NOT break or delete the existing Python `sightline/` app or Python tests** until Milestone M7.
5. Every milestone must include comprehensive Rust unit tests (`cargo test --workspace`) matching the Parity Acceptance Matrix in Section 6 and pass green on `windows-latest` in GitHub Actions.
```
