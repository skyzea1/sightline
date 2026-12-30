"""Universal prompt caching, telemetry normalization, auto context-window, and high-water-mark batch compaction."""
from __future__ import annotations

import copy
import json
import re
import uuid
from dataclasses import dataclass, field


# --- Deterministic serialization -------------------------------------------------------------

def deterministic_json(payload: object) -> str:
    """Serialize request payloads and tool schemas with stable sorted keys for KV cache hits."""
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


# --- Auto context-window resolution ----------------------------------------------------------

# Ordered regex fallback table when a provider's /models metadata omits context_length.
_CONTEXT_PATTERNS: list[tuple[re.Pattern[str], int]] = [
    (re.compile(r"gemini-(?:2\.5|2\.0|3\.|1\.5)", re.I), 1_048_576),
    (re.compile(r"gpt-4\.1", re.I), 1_047_576),
    (re.compile(r"llama-?4-?scout", re.I), 1_000_000),
    (re.compile(r"gpt-[56]|codex", re.I), 400_000),
    (re.compile(r"kimi-k(?:2\.5|3)|qwen3-(?:235b|coder)", re.I), 262_144),
    (re.compile(r"claude-|o1(?:-|$)|o3(?:-|$)|o4-mini", re.I), 200_000),
    (re.compile(r"deepseek-|kimi-k2|moonshot-v1-128k|gpt-4o|llama-?3\.[123]|llama-?4|qwen|gemma-?[34]|mistral-large", re.I), 131_072),
    (re.compile(r"moonshot-v1-32k|mistral-small", re.I), 32_768),
    (re.compile(r"moonshot-v1-8k", re.I), 8_192),
]

DEFAULT_CONTEXT = 128_000


def extract_model_context(row: dict) -> int:
    """Read context window size from any provider's /models response row."""
    if not isinstance(row, dict):
        return 0
    candidates = [
        row.get("context_length"),
        row.get("max_model_len"),
        row.get("context_window"),
        row.get("contextWindow"),
        row.get("maxContextTokens"),
        row.get("input_token_limit"),
        row.get("max_input_tokens"),
        row.get("num_ctx"),
        (row.get("top_provider") or {}).get("context_length") if isinstance(row.get("top_provider"), dict) else None,
        (row.get("details") or {}).get("context_length") if isinstance(row.get("details"), dict) else None,
        (row.get("parameters") or {}).get("num_ctx") if isinstance(row.get("parameters"), dict) else None,
    ]
    for raw in candidates:
        try:
            val = int(raw or 0)
            if val >= 4096:
                return val
        except (TypeError, ValueError):
            continue
    return 0


def resolve_context_window(provider: str, model: str, api_context: int = 0) -> int:
    """Resolve the active model's maximum context window from API metadata or built-in fallbacks."""
    try:
        if int(api_context or 0) >= 4096:
            return int(api_context)
    except (TypeError, ValueError):
        pass
    name = (model or "").strip()
    for pat, limit in _CONTEXT_PATTERNS:
        if pat.search(name):
            return limit
    if (provider or "").lower() == "gemini":
        return 1_048_576
    if (provider or "").lower() == "anthropic":
        return 200_000
    return DEFAULT_CONTEXT


def effective_context_budget(max_context: int) -> int:
    """Reserve output headroom min(16384, max_context * 0.1) so requests never overflow hard limits."""
    cap = max(8_000, int(max_context or DEFAULT_CONTEXT))
    headroom = min(16_384, int(cap * 0.1))
    return max(8_000, cap - headroom)


def resolve_memory_limit(model_context: int, config_value: str = "") -> tuple[int, int, bool]:
    """Return (display_max, effective_budget, is_auto) for Auto or manual Chat memory config."""
    raw = (config_value or "").strip().lower()
    model_cap = max(8_000, int(model_context or DEFAULT_CONTEXT))
    if not raw or raw == "auto":
        return model_cap, effective_context_budget(model_cap), True
    digits = re.sub(r"\D", "", raw)
    if digits:
        manual = max(8_000, int(digits))
        eff = min(manual, effective_context_budget(model_cap)) if model_context else manual
        return manual, max(8_000, eff), False
    return model_cap, effective_context_budget(model_cap), True


# --- Custom provider schema (future-proof multi-provider list) -------------------------------

VALID_CACHE_MODES = ("auto", "clean", "anthropic", "fireworks")


def load_custom_providers(config: dict[str, str]) -> list[dict[str, str]]:
    """Load saved custom providers from SIGHTLINE_CUSTOM_PROVIDERS JSON (or legacy single URL)."""
    raw = (config.get("SIGHTLINE_CUSTOM_PROVIDERS") or "").strip()
    out: list[dict[str, str]] = []
    if raw:
        try:
            data = json.loads(raw)
            if isinstance(data, list):
                for item in data:
                    if not isinstance(item, dict):
                        continue
                    url = str(item.get("base_url") or "").strip()
                    if not url:
                        continue
                    mode = str(item.get("cache_mode") or "clean").strip().lower()
                    if mode not in VALID_CACHE_MODES:
                        mode = "clean"
                    out.append({
                        "name": str(item.get("name") or url).strip(),
                        "base_url": url,
                        "api_key": str(item.get("api_key") or "").strip(),
                        "cache_mode": mode,
                    })
        except (ValueError, TypeError):
            pass
    legacy_url = (config.get("SIGHTLINE_BASE_URL") or "").strip()
    if legacy_url and not any(p["base_url"].rstrip("/") == legacy_url.rstrip("/") for p in out):
        mode = (config.get("SIGHTLINE_CACHE_MODE") or "clean").strip().lower()
        if mode not in VALID_CACHE_MODES:
            mode = "clean"
        out.insert(0, {
            "name": "Custom",
            "base_url": legacy_url,
            "api_key": (config.get("SIGHTLINE_API_KEY") or "").strip(),
            "cache_mode": mode,
        })
    return out


def active_custom_cache_mode(config: dict[str, str], base_url: str = "") -> str:
    """Resolve optional cache_mode for custom/Other-address providers (defaults to 'clean')."""
    target = (base_url or config.get("SIGHTLINE_BASE_URL") or "").strip().rstrip("/")
    for item in load_custom_providers(config):
        if item["base_url"].rstrip("/") == target:
            return item["cache_mode"]
    mode = (config.get("SIGHTLINE_CACHE_MODE") or "clean").strip().lower()
    return mode if mode in VALID_CACHE_MODES else "clean"


# --- Centralized per-protocol cache_adapter --------------------------------------------------

def _tag_ephemeral(message: dict) -> dict:
    """Attach Anthropic/OpenRouter cache_control={'type': 'ephemeral'} to a message without mutating input."""
    msg = copy.deepcopy(message)
    content = msg.get("content")
    cc = {"type": "ephemeral"}
    if isinstance(content, str):
        msg["content"] = [{"type": "text", "text": content, "cache_control": cc}]
    elif isinstance(content, list) and content:
        last = content[-1]
        if isinstance(last, dict):
            last["cache_control"] = cc
    return msg


def _apply_anthropic_cache_control(body: dict) -> dict:
    """Tag system prompt block and penultimate message with cache_control={'type': 'ephemeral'}."""
    out = copy.deepcopy(body)
    # Native Anthropic top-level system field (if ever used)
    if "system" in out:
        sys_val = out["system"]
        if isinstance(sys_val, str):
            out["system"] = [{"type": "text", "text": sys_val, "cache_control": {"type": "ephemeral"}}]
        elif isinstance(sys_val, list) and sys_val and isinstance(sys_val[-1], dict):
            sys_val[-1]["cache_control"] = {"type": "ephemeral"}
    msgs = out.get("messages")
    if isinstance(msgs, list) and msgs:
        if msgs[0].get("role") == "system":
            msgs[0] = _tag_ephemeral(msgs[0])
        if len(msgs) >= 3:
            msgs[-2] = _tag_ephemeral(msgs[-2])
    return out


def cache_adapter(
    provider: str,
    model: str,
    base_url: str,
    body: dict,
    session_id: str = "",
    cache_mode: str = "auto",
) -> tuple[dict, dict[str, str]]:
    """Attach ONLY the cache wire hints accepted by the active provider/endpoint.

    Returns (adapted_body, extra_headers) without mutating the caller's body dict.
    """
    prov = (provider or "").strip().lower()
    mod = (model or "").strip().lower()
    url = (base_url or "").strip().lower()
    mode = (cache_mode or "auto").strip().lower()
    if mode not in VALID_CACHE_MODES:
        mode = "auto"

    out_body = copy.deepcopy(body)
    extra_headers: dict[str, str] = {}
    sid = f"sightline-{session_id}" if session_id else ""

    # Explicit clean override (always clean OpenAI-compatible)
    if mode == "clean":
        return out_body, extra_headers

    # Custom / local endpoints: default to clean OpenAI-compatible unless explicitly configured
    if prov in ("custom", "ollama", "lmstudio"):
        if mode == "fireworks":
            if sid:
                extra_headers["x-session-affinity"] = sid
            return out_body, extra_headers
        if mode == "anthropic":
            return _apply_anthropic_cache_control(out_body), extra_headers
        return out_body, extra_headers

    # Fireworks: stable per-session x-session-affinity header, never cache_control
    if prov == "fireworks" or (mode == "fireworks") or ("fireworks.ai" in url and prov not in ("openrouter",)):
        if sid:
            extra_headers["x-session-affinity"] = sid
        return out_body, extra_headers

    # Anthropic: cache_control on system block + penultimate message
    if prov == "anthropic" or mode == "anthropic":
        return _apply_anthropic_cache_control(out_body), extra_headers

    # OpenRouter: cache_control ONLY for Anthropic/Claude models; clean payload for everything else
    if prov == "openrouter":
        if mod.startswith("anthropic/"):
            return _apply_anthropic_cache_control(out_body), extra_headers
        return out_body, extra_headers

    # OpenAI & ChatGPT (Codex): prompt_cache_key where supported
    if prov in ("openai", "codex"):
        if sid and (prov == "codex" or not url or "api.openai.com" in url):
            out_body["prompt_cache_key"] = sid
        return out_body, extra_headers

    # DeepSeek, Google Gemini, Moonshot (Kimi), Groq: automatic prefix caching with clean standard payloads
    return out_body, extra_headers


# --- Universal cache telemetry normalizer ----------------------------------------------------

def _safe_int(val: object) -> int:
    try:
        n = int(val)  # type: ignore[arg-type]
        return n if n > 0 else 0
    except (TypeError, ValueError):
        return 0


def normalize_cached_tokens(usage: dict | None, headers: dict | object | None = None) -> int:
    """Extract cached input tokens from any provider's usage payload or HTTP response headers."""
    if isinstance(usage, dict):
        details = usage.get("prompt_tokens_details")
        if isinstance(details, dict):
            n = _safe_int(details.get("cached_tokens"))
            if n:
                return n
        for key in (
            "prompt_cache_hit_tokens",      # DeepSeek
            "cache_read_input_tokens",      # Anthropic
            "cachedContentTokenCount",      # Google Gemini
            "cached_tokens",                # Moonshot / custom OpenAI-compatible fallbacks
            "cachedInputTokens",            # Codex app-server
        ):
            n = _safe_int(usage.get(key))
            if n:
                return n
        # Nested Gemini usageMetadata fallback
        meta = usage.get("usageMetadata")
        if isinstance(meta, dict):
            n = _safe_int(meta.get("cachedContentTokenCount"))
            if n:
                return n

    # Fireworks response header fallback: fireworks-cached-prompt-tokens
    if headers is not None:
        val = None
        if hasattr(headers, "get"):
            val = headers.get("fireworks-cached-prompt-tokens") or headers.get("Fireworks-Cached-Prompt-Tokens")
            if val is None and hasattr(headers, "items"):
                for k, v in headers.items():
                    if str(k).lower() == "fireworks-cached-prompt-tokens":
                        val = v
                        break
        n = _safe_int(val)
        if n:
            return n
    return 0


# --- Strictly append-only conversation history + 80% high-water-mark batch compaction --------

IMAGE_TOKEN_ESTIMATE = 1_024
HIGH_WATER_RATIO = 0.88
UNCHANGED_SCREEN_MARKER = "[Screen & controls unchanged from previous step — refer to the last observation above]"


def estimate_content_tokens(content: object) -> int:
    if isinstance(content, str):
        return max(1, len(content) // 4) if content else 0
    if isinstance(content, list):
        total = 0
        for part in content:
            if not isinstance(part, dict):
                continue
            kind = part.get("type")
            if kind == "text":
                total += max(1, len(str(part.get("text") or "")) // 4)
            elif kind in ("image_url", "image"):
                total += IMAGE_TOKEN_ESTIMATE
        return total
    return 0


def _fmt_tok(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}K" if n < 100_000 else f"{round(n / 1_000)}K"
    return str(n)


@dataclass
class CompactionResult:
    before_tokens: int
    after_tokens: int
    dropped_turns: int
    note: str


def _extract_text_only(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        chunks = [str(p.get("text") or "") for p in content if isinstance(p, dict) and p.get("type") == "text"]
        has_img = any(isinstance(p, dict) and p.get("type") in ("image_url", "image") for p in content)
        joined = "\n".join(c for c in chunks if c)
        return (joined + ("\n[screenshot pruned]" if has_img else "")).strip()
    return str(content or "")


def _summarize_older_messages(older: list[dict]) -> str:
    """Condense older turns into a compact <compacted_history> block, pruning screenshots and bulky UIA trees."""
    lines: list[str] = []
    for msg in older:
        role = msg.get("role", "user")
        txt = _extract_text_only(msg.get("content", ""))
        if not txt:
            continue
        if role == "assistant":
            compact = " ; ".join(x.strip() for x in txt.splitlines() if x.strip())
            if compact:
                lines.append(f"- Assistant: {compact[:260]}")
        else:
            # Keep task/done/note/window header lines; strip giant UIA control dumps
            kept: list[str] = []
            in_screen = False
            for raw_line in txt.splitlines():
                s = raw_line.strip()
                if not s:
                    continue
                if s.startswith("Screen now"):
                    in_screen = True
                    kept.append(s[:120])
                    continue
                if s.startswith("(end of screen)"):
                    in_screen = False
                    continue
                if in_screen:
                    # Keep only window header / observation line, drop bulky control listings
                    if s.startswith(("Window:", "Observation", "New in the Downloads", "[Screen & controls")):
                        kept.append(s[:160])
                    continue
                if s.startswith(("Task:", "Current user request:", "Done so far", "New results:", "Note:", "Goal:", "+", "x ", "From ", "<compacted_history")):
                    kept.append(s[:220])
                elif len(kept) < 4:
                    kept.append(s[:160])
            summary_line = " | ".join(kept)[:400]
            if summary_line:
                lines.append(f"- Step: {summary_line}")
    # Keep bounded size so compacted prefix is always lightweight
    body = "\n".join(lines[-80:])
    if len(body) > 12_000:
        body = body[-12_000:]
    return f"<compacted_history>\nEarlier turns compacted to stay within context budget:\n{body}\n</compacted_history>"


@dataclass
class ConversationHistory:
    """Strictly append-only multi-turn history with 80% high-water-mark batch compaction."""
    session_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    messages: list[dict] = field(default_factory=list)
    last_screen_text: str = ""
    last_done_count: int = 0
    last_tokens_in: int = 0
    compact_count: int = 0

    def reset(self) -> None:
        """Reset history and rotate session_id (only when user starts a new chat / clears session)."""
        self.session_id = uuid.uuid4().hex
        self.messages.clear()
        self.last_screen_text = ""
        self.last_done_count = 0
        self.last_tokens_in = 0
        self.compact_count = 0

    def dedup_screen(self, screen_text: str, has_image: bool = False) -> str:
        """Minimize fresh per-step tokens for 95%+ prompt cache hits via exact dedup and UIA line-delta encoding."""
        if not screen_text:
            return screen_text
        if self.messages and len(screen_text) > 300:
            if screen_text == self.last_screen_text:
                return UNCHANGED_SCREEN_MARKER
            # Smart UIA delta: if same window & >=70% of control lines are identical, send only changed lines!
            if self.last_screen_text and len(self.last_screen_text) > 500:
                prev_lines = self.last_screen_text.splitlines()
                cur_lines = screen_text.splitlines()
                if prev_lines and cur_lines and prev_lines[0] == cur_lines[0] and len(cur_lines) >= 12:
                    prev_set = set(prev_lines[1:])
                    changed = [ln for ln in cur_lines[1:] if ln not in prev_set]
                    unchanged_n = (len(cur_lines) - 1) - len(changed)
                    if unchanged_n >= int((len(cur_lines) - 1) * 0.70):
                        self.last_screen_text = screen_text
                        if not changed:
                            return UNCHANGED_SCREEN_MARKER
                        delta_body = "\n".join(changed[:80])
                        return f"{cur_lines[0]}\n[Screen delta — {unchanged_n} unchanged controls omitted]\n{delta_body}"
        self.last_screen_text = screen_text
        return screen_text

    def estimate_tokens(self, system: str, next_user_content: object = "") -> int:
        est = estimate_content_tokens(system) + sum(estimate_content_tokens(m.get("content")) for m in self.messages) + estimate_content_tokens(next_user_content)
        # Prefer actual provider-reported prompt tokens when larger and recent
        if self.last_tokens_in > 0 and self.messages:
            delta = estimate_content_tokens(self.messages[-1].get("content")) + estimate_content_tokens(next_user_content)
            return max(est, self.last_tokens_in + delta)
        return est

    def append_turn(self, user_content: object, assistant_text: str) -> None:
        """Append one immutable user+assistant turn. Prior turns are NEVER mutated."""
        self.messages.append({"role": "user", "content": copy.deepcopy(user_content)})
        self.messages.append({"role": "assistant", "content": assistant_text})

    def maybe_compact(
        self,
        system: str,
        next_user_content: object,
        budget: int,
        keep_turns: int = 5,
        force: bool = False,
    ) -> CompactionResult | None:
        """Stay strictly append-only below 80% of budget; run one batch compaction at >= 80%."""
        if not self.messages:
            return None
        threshold = int(max(8_000, budget) * HIGH_WATER_RATIO)
        before = self.estimate_tokens(system, next_user_content)
        if not force and before < threshold:
            return None
        keep_msgs = max(2, min(keep_turns, 6) * 2)
        if len(self.messages) <= keep_msgs:
            # Even with <= keep_msgs, prune old images only if forced or still over threshold
            if len(self.messages) <= 2:
                return None
            keep_msgs = 2
        older = self.messages[:-keep_msgs]
        recent = self.messages[-keep_msgs:]
        block = _summarize_older_messages(older)
        compacted_pair = [
            {"role": "user", "content": block},
            {"role": "assistant", "content": "Understood. I have the compacted history and will continue from the latest state."},
        ]
        self.messages = compacted_pair + recent
        self.last_screen_text = ""   # force full screen on next step after compaction
        self.last_tokens_in = 0
        self.compact_count += 1
        after = self.estimate_tokens(system, next_user_content)
        dropped_turns = max(1, len(older) // 2)
        note = f"Compacted history: {_fmt_tok(before)} -> {_fmt_tok(after)} tok"
        return CompactionResult(before, after, dropped_turns, note)
