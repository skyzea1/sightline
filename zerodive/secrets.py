"""Encrypted API key storage (Windows DPAPI CryptProtectData) and universal log redaction."""
from __future__ import annotations

import base64
import ctypes
import json
import os
import re
import sys
from ctypes import wintypes
from pathlib import Path
from typing import Iterable

_ENTROPY = b"ZeroDive-API-Vault-v1"
_CRYPTPROTECT_UI_FORBIDDEN = 0x1

_SECRET_EXACT = frozenset({
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "FIREWORKS_API_KEY",
    "DEEPSEEK_API_KEY",
    "OPENROUTER_API_KEY",
    "GEMINI_API_KEY",
    "MOONSHOT_API_KEY",
    "GROQ_API_KEY",
    "MISTRAL_API_KEY",
    "ASSEMBLYAI_API_KEY",
    "SPEECHMATICS_API_KEY",
    "DEEPGRAM_API_KEY",
    "ZERODIVE_API_KEY",
    "CODEX_API_KEY",
})

_NON_SECRET_KEYS = frozenset({
    "ZERODIVE_USE_SYSTEM_KEYS",
    "ZERODIVE_BASE_URL",
    "ZERODIVE_CACHE_MODE",
    "ZERODIVE_MEMORY",
    "ZERODIVE_VISION",
    "ZERODIVE_PROMPT",
    "ZERODIVE_CURSOR_MODE",
    "ZERODIVE_GHOST_CURSOR",
})

_REDACT_PATTERNS = [
    re.compile(r"\bsk-(?:proj-|ant-|or-v1-)?[A-Za-z0-9_-]{12,}\b"),
    re.compile(r"\bfw_[A-Za-z0-9_-]{12,}\b"),
    re.compile(r"\bgsk_[A-Za-z0-9_-]{12,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),
    re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._~+/=-]{12,}"),
    re.compile(r"(?i)((?:x-api-key|api[_-]?key|authorization|token|secret)\s*[:=]\s*['\"]?)[A-Za-z0-9._~+/=-]{12,}"),
]


def is_secret_key(name: str) -> bool:
    """Return True if an environment/setting name holds an API key, token, or secret."""
    n = (name or "").strip().upper()
    if not n or n in _NON_SECRET_KEYS:
        return False
    if n in _SECRET_EXACT:
        return True
    return n.endswith(("_API_KEY", "_SECRET", "_TOKEN", "_AUTH_KEY"))


def vault_for(env_path: Path) -> Path:
    """Store the DPAPI encrypted vault alongside the target .env file."""
    return env_path.parent / "secrets.dpapi"


# --- Windows DPAPI ctypes bindings -----------------------------------------------------------

if sys.platform == "win32":
    class _DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    _crypt32 = ctypes.windll.crypt32
    _kernel32 = ctypes.windll.kernel32
    _kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
    _kernel32.LocalFree.restype = wintypes.HLOCAL

    def _to_blob(data: bytes) -> tuple[_DATA_BLOB, ctypes.Array]:
        buf = ctypes.create_string_buffer(data, len(data))
        return _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    def protect(plaintext: str) -> str:
        """Encrypt plaintext bound to the current Windows user profile via DPAPI."""
        raw = plaintext.encode("utf-8")
        in_blob, _b1 = _to_blob(raw)
        ent_blob, _b2 = _to_blob(_ENTROPY)
        out_blob = _DATA_BLOB()
        ok = _crypt32.CryptProtectData(
            ctypes.byref(in_blob),
            "ZeroDive API Key",
            ctypes.byref(ent_blob),
            None,
            None,
            _CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(out_blob),
        )
        if not ok:
            raise OSError("Windows DPAPI CryptProtectData failed")
        try:
            enc = ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            _kernel32.LocalFree(out_blob.pbData)
        return "dpapi:" + base64.b64encode(enc).decode("ascii")

    def unprotect(token: str) -> str:
        """Decrypt a DPAPI-protected token for the current Windows user profile."""
        if not token.startswith("dpapi:"):
            if token.startswith("vault600:"):
                return base64.b64decode(token[9:].encode("ascii")).decode("utf-8")
            return token
        raw = base64.b64decode(token[6:].encode("ascii"))
        in_blob, _b1 = _to_blob(raw)
        ent_blob, _b2 = _to_blob(_ENTROPY)
        out_blob = _DATA_BLOB()
        ok = _crypt32.CryptUnprotectData(
            ctypes.byref(in_blob),
            None,
            ctypes.byref(ent_blob),
            None,
            None,
            _CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(out_blob),
        )
        if not ok:
            raise OSError("Windows DPAPI CryptUnprotectData failed")
        try:
            dec = ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            _kernel32.LocalFree(out_blob.pbData)
        return dec.decode("utf-8")
else:
    def protect(plaintext: str) -> str:
        return "vault600:" + base64.b64encode(plaintext.encode("utf-8")).decode("ascii")

    def unprotect(token: str) -> str:
        if token.startswith("vault600:"):
            return base64.b64decode(token[9:].encode("ascii")).decode("utf-8")
        return token


# --- Vault file I/O & seamless .env migration ------------------------------------------------

def load_vault(vault_path: Path) -> dict[str, str]:
    """Read and decrypt all secrets from the vault file."""
    if not vault_path.exists():
        return {}
    try:
        raw = json.loads(vault_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return {}
    except (OSError, ValueError):
        return {}
    out: dict[str, str] = {}
    for k, v in raw.items():
        if not isinstance(k, str) or not isinstance(v, str) or not v:
            continue
        try:
            out[k] = unprotect(v)
        except Exception:  # noqa: BLE001
            continue
    return out


def _read_raw_vault(vault_path: Path) -> dict[str, str]:
    if not vault_path.exists():
        return {}
    try:
        raw = json.loads(vault_path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_raw_vault(vault_path: Path, data: dict[str, str]) -> None:
    vault_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = vault_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    if os.name != "nt":
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
    tmp.replace(vault_path)


def set_secret(vault_path: Path, name: str, value: str) -> None:
    data = _read_raw_vault(vault_path)
    data[name] = protect(value)
    _write_raw_vault(vault_path, data)


def delete_secret(vault_path: Path, name: str) -> None:
    if not vault_path.exists():
        return
    data = _read_raw_vault(vault_path)
    if name in data:
        del data[name]
        _write_raw_vault(vault_path, data)


def migrate_env_file(env_path: Path, vault_path: Path | None = None) -> int:
    """Migrate any plaintext secret keys in .env into the encrypted DPAPI vault and strip them from .env."""
    if not env_path.exists() or os.environ.get("ZERODIVE_ENV_PLAINTEXT") == "1":
        return 0
    vp = vault_path or vault_for(env_path)
    lines = env_path.read_text(encoding="utf-8-sig").splitlines()
    kept: list[str] = []
    migrated = 0
    raw_vault = _read_raw_vault(vp)
    dirty_vault = False
    dirty_env = False

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            kept.append(line)
            continue
        name, _, raw_val = stripped.partition("=")
        key = name.strip()
        val = raw_val.strip().strip("\"'")
        if is_secret_key(key) and val:
            raw_vault[key] = protect(val)
            dirty_vault = True
            dirty_env = True
            migrated += 1
            continue
        if key == "ZERODIVE_CUSTOM_PROVIDERS" and val:
            try:
                items = json.loads(val)
                if isinstance(items, list):
                    changed_items = False
                    for idx, item in enumerate(items):
                        if isinstance(item, dict):
                            ak = str(item.get("api_key") or "").strip()
                            if ak and not ak.startswith("vault:"):
                                ref = f"CUSTOM_PROVIDER_KEY_{idx}"
                                raw_vault[ref] = protect(ak)
                                item["api_key"] = f"vault:{ref}"
                                dirty_vault = True
                                changed_items = True
                                migrated += 1
                    if changed_items:
                        kept.append(f"{key}={json.dumps(items, ensure_ascii=False)}")
                        dirty_env = True
                        continue
            except (ValueError, TypeError):
                pass
        kept.append(line)

    if dirty_vault:
        _write_raw_vault(vp, raw_vault)
    if dirty_env:
        env_path.write_text(("\n".join(kept) + "\n") if kept else "", encoding="utf-8")
    return migrated


# --- Universal secret redaction for logs, errors, and saved history --------------------------

def redact_secrets(text: str, extra_secrets: Iterable[str] = ()) -> str:
    """Redact known secret values and common API-key patterns from any log/error string."""
    if not text:
        return text
    out = str(text)
    for secret in extra_secrets:
        s = (secret or "").strip()
        if len(s) >= 8 and s in out:
            out = out.replace(s, "[REDACTED]")
    for pat in _REDACT_PATTERNS:
        if pat.groups:
            out = pat.sub(r"\1[REDACTED]", out)
        else:
            out = pat.sub("[REDACTED]", out)
    return out


def redact_obj(obj: object, extra_secrets: Iterable[str] = ()) -> object:
    """Recursively redact secrets inside JSON-serializable log payloads."""
    if isinstance(obj, str):
        return redact_secrets(obj, extra_secrets)
    if isinstance(obj, dict):
        return {k: ("[REDACTED]" if is_secret_key(str(k)) else redact_obj(v, extra_secrets)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact_obj(v, extra_secrets) for v in obj]
    if isinstance(obj, tuple):
        return tuple(redact_obj(v, extra_secrets) for v in obj)
    return obj
