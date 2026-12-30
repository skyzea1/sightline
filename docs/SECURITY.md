# Security, Zero-Trust Audit & Encrypted Key Storage

This fork (`skyzea1/sightline`) is built exclusively in public GitHub Actions (`windows-latest`) from audited source code, with zero third-party telemetry and encrypted at-rest secret storage.

## 1. Windows DPAPI Encrypted Key Storage (`sightline/secrets.py`)

- Every provider API key (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `FIREWORKS_API_KEY`, `DEEPSEEK_API_KEY`, `OPENROUTER_API_KEY`, `GEMINI_API_KEY`, `MOONSHOT_API_KEY`, `GROQ_API_KEY`, `MISTRAL_API_KEY`, `ASSEMBLYAI_API_KEY`, `SPEECHMATICS_API_KEY`, `DEEPGRAM_API_KEY`, `SIGHTLINE_API_KEY`, and any custom `*_API_KEY`/`*_TOKEN`/`*_SECRET`) is encrypted with **Windows DPAPI** (`CryptProtectData` with `CRYPTPROTECT_UI_FORBIDDEN` and app-scoped entropy).
- Encrypted blobs are stored in `%LOCALAPPDATA%\Sightline\secrets.dpapi` and are cryptographically tied to your current Windows user profile—copying the file to another user account or another PC cannot decrypt your keys.
- **Automatic seamless migration:** On startup, any legacy plaintext API keys found in `%LOCALAPPDATA%\Sightline\.env` (or `SIGHTLINE_CUSTOM_PROVIDERS`) are automatically encrypted into `secrets.dpapi` and stripped from `.env`. Non-secret preferences (vision mode, chat memory, custom URLs, cursor mode) remain in `.env`.
- **Optional dev override:** Set `SIGHTLINE_ENV_PLAINTEXT=1` in your process environment only if you intentionally want local development `.env` files left untouched.

## 2. Log, Error & History Redaction

- `sightline/secrets.py:redact_secrets()` and `redact_obj()` scrub both exact active secret values from memory and common provider key patterns (`sk-...`, `sk-proj-...`, `sk-ant-...`, `sk-or-v1-...`, `fw_...`, `gsk_...`, `AIza...`, `Bearer ...`, `x-api-key`) before writing to:
  - Session debug logs (`agent.py:_write`)
  - Provider error messages (`models.py:_reason`)
  - Persisted local chat histories (`%LOCALAPPDATA%\Sightline\chats\*.json`)

## 3. Where Your Data Lives

| Path | Contents |
|---|---|
| `%LOCALAPPDATA%\Sightline\secrets.dpapi` | DPAPI-encrypted API keys (user-profile bound) |
| `%LOCALAPPDATA%\Sightline\.env` | Non-secret settings (model preferences, cursor mode, cache mode, custom URLs) |
| `%LOCALAPPDATA%\Sightline\window.json` | Last chosen model, thinking effort, STT/TTS selection, window position |
| `%LOCALAPPDATA%\Sightline\chats\` | Local persistent chat history (redacted) |
| `%LOCALAPPDATA%\Sightline\models\` | Optional local STT/TTS models (Moonshine & Kokoro), unloadable/deletable from **Settings → Advanced → Local models** |

## 4. Verification & Checksums

- Every GitHub Release publishes `Sightline-vX.Y.Z-Setup.exe`, `Sightline-vX.Y.Z-Portable.exe`, and `SHA256SUMS.txt` (also embedded inline in the release notes).
- Sightline's in-app updater verifies downloaded release binaries against `SHA256SUMS.txt` before applying updates.
