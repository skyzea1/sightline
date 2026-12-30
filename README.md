<h1 align="center"><img src="launcher/logo.png" width="460" alt="Sightline"></h1>

<p align="center"><b>Voice-first & background multitasking Windows desktop agent, powered by any AI model.</b></p>

<p align="center">
  <img src="https://img.shields.io/badge/Windows-0078D4?logo=windows&logoColor=white" alt="Windows">
  <img src="https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white" alt="Python 3.13">
  <img src="https://img.shields.io/badge/DPAPI_Encrypted_Keys-2ea44f" alt="DPAPI Encrypted Keys">
  <img src="https://img.shields.io/badge/Prompt_Caching-90--95%25-38bdf8" alt="Prompt Caching">
  <img src="https://img.shields.io/badge/License-MIT-blue" alt="MIT License">
</p>

<p align="center">
  <a href="#installation">Installation</a> ·
  <a href="#key-features">Key Features</a> ·
  <a href="docs/MULTITASKING.md">Multitasking & Ghost Cursor</a> ·
  <a href="docs/CACHING_AND_CONTEXT.md">Prompt Caching</a> ·
  <a href="docs/TELEMETRY.md">Telemetry Bar</a> ·
  <a href="docs/SECURITY.md">Security</a> ·
  <a href="docs/UI_GUIDELINES.md">UI Guidelines</a> ·
  <a href="CHANGELOG.md">Changelog</a>
</p>

> **Fork notice:** This repository (`skyzea1/sightline`) is an actively enhanced, security-audited Windows fork of [ZeroTheGOAT/zero-dive](https://github.com/ZeroTheGOAT/zero-dive) (MIT License). All releases are built transparently from source via GitHub Actions on `windows-latest` with SHA-256 verification. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) and [LICENSE](LICENSE).

---

## Installation

Download the latest release from [**GitHub Releases**](https://github.com/skyzea1/sightline/releases/latest) — **no Python installation required**:

- **Windows Installer (`Sightline-vX.Y.Z-Setup.exe`)** — Per-user Inno Setup installer (`%LOCALAPPDATA%\Programs\Sightline`), no Admin rights required, Start Menu shortcut, clean uninstaller, and built-in in-app updates.
- **Standalone Portable (`Sightline-vX.Y.Z-Portable.exe`)** — Single self-contained `.exe` you can run from any folder.
- **In-App Updates:** Open **Settings → Check for updates** anytime to download, SHA-256 verify, and install the latest version automatically.

---

## Key Features

### 1. True 2-Cursor Multitasking & Per-Window Background Vision
- **3-Tier Zero-Steal Engine (`Dual cursor (Strict)` default):** Runs Tier-1 Windows UI Automation (`InvokePattern`, `ValuePattern.SetValue`) → Tier-2 Win32 `PostMessageW` (`WM_LBUTTONDOWN`/`WM_CHAR`/`WM_MOUSEWHEEL`) paired with `PrintWindow(PW_RENDERFULLCONTENT)` per-window background vision—seeing and acting inside covered windows without ever calling `SetCursorPos`, `SendInput`, or `SetForegroundWindow`.
- **Click-through Virtual Ghost Cursor:** A translucent glowing pointer + ripple ring (`WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE`) shows where Sightline acts in the background while your real cursor stays 100% yours. Toggle anytime in **Settings → Advanced & API settings**.
- **Pinned Window & Browser Tab Tracking:** Pins your target `HWND` and Chromium `TabItem` at task start, resolves inactive tabs via `focus`, and lets you keep typing in another app while Sightline finishes the job.
- Read more: [docs/MULTITASKING.md](docs/MULTITASKING.md)

### 2. Universal Prompt Caching, Auto Context & 80% Batch Compaction
- **Strictly append-only history & deterministic JSON:** Keeps system prompt and prior turns byte-for-byte identical across steps, suppresses unchanged UIA trees, and targets **90–95%+ KV-cache hit rates**.
- **Centralized `cache_adapter`:** Automatically applies `x-session-affinity` (Fireworks), `cache_control: ephemeral` (Anthropic & OpenRouter Claude models), `prompt_cache_key` (OpenAI/Codex), and clean standard payloads for DeepSeek, Google Gemini, Moonshot (Kimi), Groq, Ollama, LM Studio, and Custom endpoints.
- **Auto Model Context & Batch Compaction:** `Auto (Follow model context)` dynamically tracks the selected model's real context limit, reserves output headroom, and runs one batch compaction only when usage reaches **80%**.
- Read more: [docs/CACHING_AND_CONTEXT.md](docs/CACHING_AND_CONTEXT.md)

### 3. Security & Windows DPAPI Encrypted Key Storage
- **Encrypted at rest:** API keys are encrypted via Windows **DPAPI** (`CryptProtectData`) bound to your Windows user profile in `%LOCALAPPDATA%\Sightline\secrets.dpapi`, with seamless automatic migration from legacy plaintext `.env` files.
- **Automatic log redaction:** Secrets and API key patterns are scrubbed from session logs, provider error dialogs, and saved chat histories.
- **Safety confirmations:** Risky clicks (send, delete, purchase, terminal commands) require explicit confirmation before executing.
- Read more: [docs/SECURITY.md](docs/SECURITY.md)

### 4. Voice, Multi-Provider AI & Telemetry UI
- **Any LLM provider:** Fireworks, DeepSeek, OpenRouter, OpenAI, ChatGPT (via Codex), Anthropic, Google Gemini, Moonshot (Kimi), Groq, Ollama, LM Studio, or any custom OpenAI-compatible URL.
- **Cloud & Local STT/TTS:** Supports AssemblyAI, Speechmatics, Deepgram (Nova-3 & Aura-2), OpenAI, Mistral, Groq, plus optional offline Moonshine STT & Kokoro TTS with a built-in RAM manager (unload or delete models anytime).
- **Telemetry Status Bar & Popovers:** Live **Session statistics** (turns, steps, TTFT, tok/s), **Token usage** (normalized cache hit %), and **Context used** breakdown ring. Read more: [docs/TELEMETRY.md](docs/TELEMETRY.md).
- **System Tray & Chat History:** Clicking `×` minimizes cleanly to the Windows system tray; persistent local chat history is browsable in **Settings → Chat history**.

---

## Development & Testing

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt pytest
.venv\Scripts\python -m pytest -q tests/test_gui_settings.py tests/test_models.py tests/test_chat.py tests/test_permission.py
```

Releases follow `vMAJOR.[0-9].[0-9]` (see [VERSIONING.md](VERSIONING.md)). For architecture background, see [DESIGN.md](DESIGN.md) and [docs/guide.md](docs/guide.md).
