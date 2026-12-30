# Universal Prompt Caching, Auto Model Context & 80% Batch Compaction

Sightline's caching layer (`sightline/cache.py`) is built to sustain **90–95%+ KV-cache hit rates** across long multi-step tasks on every supported LLM provider.

## 1. Universal Prompt-Caching Core

1. **Strictly append-only multi-turn history:** The static `system` prompt and all prior `user`/`assistant` turns (including earlier screenshots) remain byte-for-byte identical across steps within a session. Nothing is edited or dropped mid-task until compaction triggers.
2. **Zero volatile data in the prefix:** Timestamps, active window titles, step counters, and live cursor coordinates appear only inside the *latest* appended user observation message.
3. **Deterministic serialization:** Every JSON request body is encoded with `sort_keys=True` (`deterministic_json`), preventing spurious cache misses from key reordering.
4. **Redundant screen suppression:** When `Screen & controls` has not changed since the previous step, Sightline sends a compact marker (`[Screen & controls unchanged from previous step — refer to the last observation above]`) instead of re-sending a 20K–30K UIA tree.

## 2. Per-Provider Wire Hints (`cache_adapter`)

| Provider | Wire Caching Strategy |
|---|---|
| **Fireworks** | Stable per-session HTTP header `x-session-affinity: sightline-<uuid>` (rotated only on `New chat`). No `cache_control`. |
| **Anthropic** | Attaches `cache_control: {"type": "ephemeral"}` to the system prompt block and the penultimate message (`messages[-2]`). |
| **OpenRouter** | Attaches `cache_control: {"type": "ephemeral"}` **only** when the selected model ID starts with `anthropic/`; clean payload for all other models. |
| **OpenAI & ChatGPT (Codex)** | Sends `prompt_cache_key: sightline-<uuid>` where supported (auto-falls back cleanly if rejected by a proxy). |
| **DeepSeek, Google Gemini, Moonshot (Kimi), Groq** | Clean standard payloads relying on automatic server-side prefix caching. |
| **Other address / Ollama / LM Studio / Custom** | Defaults to **Clean OpenAI-compatible** (zero vendor headers or `cache_control`) so local servers and relays never fail with `400 Bad Request`. Supports per-provider `cache_mode` (`clean`, `auto`, `anthropic`, `fireworks`) via **Settings → Advanced & API settings → Custom cache mode** or `SIGHTLINE_CUSTOM_PROVIDERS`. |

## 3. Universal Cached-Token Telemetry Normalizer

`normalize_cached_tokens()` reads cached prompt token counts from whichever format the active provider returns:
- `usage.prompt_tokens_details.cached_tokens` (Fireworks, OpenAI, Codex, OpenRouter, Groq, Moonshot)
- `usage.prompt_cache_hit_tokens` (DeepSeek)
- `usage.cache_read_input_tokens` (Anthropic)
- `usage.cachedContentTokenCount` (Google Gemini)
- `usage.cached_tokens` / `usage.cachedInputTokens` (Moonshot, Codex, custom relays)
- `fireworks-cached-prompt-tokens` HTTP response header (Fireworks fallback)

## 4. Auto Model Context & 80% High-Water-Mark Batch Compaction

- **Auto context window (`Settings → Advanced & API settings → Chat memory`):** Defaults to **`Auto (Follow model context)`**, dynamically reading `context_length` / `max_model_len` / `num_ctx` from the provider's `/models` endpoint (with a built-in fallback table) and reserving `min(16384, max_context * 0.1)` output headroom.
- **No per-step sliding window:** Sliding windows destroy KV-cache prefixes on every single turn. Instead, Sightline stays strictly append-only until estimated context reaches **80%** of the active budget.
- **Single-shot batch compaction:** At 80%, older turns and superseded screenshots/UIA trees are condensed once into a `<compacted_history>` block while keeping the system prompt intact and preserving the last **5 turns** verbatim, logging `Compacted history: <before> -> <after> tok` in the chat view before resuming append-only caching.
