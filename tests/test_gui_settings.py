"""Tests for GUI-managed settings (.env persistence without manual editing) and frozen asset resolution."""
from __future__ import annotations

from zerodive import look, models


def test_save_and_unset_env(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    monkeypatch.setattr(models, "ENV", env_file)
    monkeypatch.setattr(models, "CONFIG", {})
    models.save_env("ZERODIVE_VISION", "always")
    assert models.CONFIG["ZERODIVE_VISION"] == "always"
    assert "ZERODIVE_VISION=always" in env_file.read_text(encoding="utf-8")

    models.save_env("ZERODIVE_API_KEY", "sk-test-123")
    assert models.CONFIG["ZERODIVE_API_KEY"] == "sk-test-123"

    models.unset_env("ZERODIVE_API_KEY")
    assert "ZERODIVE_API_KEY" not in models.CONFIG
    assert "ZERODIVE_API_KEY" not in env_file.read_text(encoding="utf-8")
    assert "ZERODIVE_VISION=always" in env_file.read_text(encoding="utf-8")


def test_bundle_assets_exist():
    assert (models.BUNDLE / "zerodive" / "silero_vad_v6.onnx").exists()
    assert (models.BUNDLE / "zerodive" / "zerodive.ico").exists()
    assert len(list((models.BUNDLE / "skills").glob("*.game.json"))) >= 10
    assert look.GEAR in look._APPLE


def test_fireworks_model_names(monkeypatch):
    rows = [
        {"id": "accounts/fireworks/models/deepseek-v4p1-fast", "supports_image_input": False},
        {"id": "accounts/fireworks/routers/deepseek-v4p1-turbo", "supports_image_input": True},
        {"id": "accounts/fireworks/models/glm-5p4", "supports_thinking": False},
    ]
    monkeypatch.setattr(models, "_rows", lambda provider, params=None: rows)
    offers = models.list_models("fireworks")
    by_id = {o.id: o for o in offers}
    assert by_id["accounts/fireworks/models/deepseek-v4p1-fast"].title == "deepseek-v4p1-fast"
    assert by_id["accounts/fireworks/models/deepseek-v4p1-fast"].vision is False
    assert by_id["accounts/fireworks/routers/deepseek-v4p1-turbo"].title == "deepseek-v4p1-turbo (router)"
    assert by_id["accounts/fireworks/routers/deepseek-v4p1-turbo"].vision is True
    assert by_id["accounts/fireworks/models/glm-5p4"].title == "glm-5p4"
    assert by_id["accounts/fireworks/models/glm-5p4"].levels == []


def test_updater_version_and_sha(tmp_path, monkeypatch):
    import hashlib
    import pytest
    from zerodive import updater

    assert updater.is_newer("v1.0.2", "v1.0.1") is True
    assert updater.is_newer("v1.0.1", "v1.0.1") is False
    assert updater.is_newer("v1.0.0", "v1.0.1") is False
    assert updater.is_newer("v1.1.0", "v1.0.9") is True

    payload = b"fake-exe-bytes"
    good_sha = hashlib.sha256(payload).hexdigest()
    assert updater.parse_sha256sums(f"{good_sha}  ZeroDive.exe\n") == good_sha
    assert updater.parse_sha256sums("notahash ZeroDive.exe\n") == ""

    class _FakeResp:
        def __init__(self, text="", data=b""):
            self.text = text
            self._data = data
            self.headers = {"content-length": str(len(data))}
        def raise_for_status(self): pass
        def iter_bytes(self, chunk_size=1024): yield self._data
        def __enter__(self): return self
        def __exit__(self, *a): pass

    info = updater.ReleaseInfo(
        tag="v1.0.9",
        exe_url="https://github.com/skyzea1/zero-dive/releases/download/v1.0.9/ZeroDive.exe",
        sums_url="https://github.com/skyzea1/zero-dive/releases/download/v1.0.9/SHA256SUMS.txt",
        size=len(payload),
        page_url="https://github.com/skyzea1/zero-dive/releases/tag/v1.0.9",
    )
    target = tmp_path / "ZeroDive.exe"
    target.write_bytes(b"old")

    # Valid hash succeeds
    monkeypatch.setattr(updater.httpx, "get", lambda *a, **k: _FakeResp(text=f"{good_sha}  ZeroDive.exe\n"))
    monkeypatch.setattr(updater.httpx, "stream", lambda *a, **k: _FakeResp(data=payload))
    staged = updater.download_and_verify(info, target)
    assert staged.read_bytes() == payload

    # Tampered hash is rejected and staged file removed
    bad_sha = "0" * 64
    monkeypatch.setattr(updater.httpx, "get", lambda *a, **k: _FakeResp(text=f"{bad_sha}  ZeroDive.exe\n"))
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        updater.download_and_verify(info, target)
    assert not staged.exists()


def test_fireworks_levels_official():
    assert models.levels_of("fireworks", "accounts/fireworks/models/deepseek-v4") == ["none", "low", "medium", "high", "xhigh", "max"]
    assert models.PROVIDERS["fireworks"].extra == {"reasoning_effort": "none"}
    assert look.INFO in look._APPLE


def test_updater_clean_env():
    import os
    from zerodive import updater

    dirty = {
        "_MEIPASS2": r"C:\Temp\_MEI000026e82",
        "_PYI_ARCHIVE_FILE": r"C:\ZeroDive.exe",
        "_PYI_PARENT_PROCESS_LEVEL": "1",
        "TCL_LIBRARY": r"C:\Temp\_MEI000026e82\tcl",
        "PATH": os.pathsep.join([r"C:\Temp\_MEI000026e82", r"C:\Windows\System32"]),
        "KEEP_ME": "yes",
    }
    cleaned = updater._clean_env(dirty)
    assert "_MEIPASS2" not in cleaned
    assert "_PYI_ARCHIVE_FILE" not in cleaned
    assert "_PYI_PARENT_PROCESS_LEVEL" not in cleaned
    assert "TCL_LIBRARY" not in cleaned
    assert "_MEI000026e82" not in cleaned["PATH"]
    assert r"C:\Windows\System32" in cleaned["PATH"]
    assert cleaned["KEEP_ME"] == "yes"


def test_v106_features(tmp_path, monkeypatch):
    from zerodive import natural, voice

    # 1. Fireworks cached 4-level list in window.json must still refresh to official 6 levels
    monkeypatch.setitem(models.CONFIG, "FIREWORKS_API_KEY", "fw-test-key")
    stale_known = {"title": "DeepSeek V4", "levels": ["none", "low", "medium", "high"], "vision": True, "most": 131072}
    m = models.Model("fireworks:accounts/fireworks/models/deepseek-v4", "high", known=stale_known)
    assert m.levels == ["none", "low", "medium", "high", "xhigh", "max"]
    m.close()

    # 2. AssemblyAI & Speechmatics STT + Cloud TTS registration and headers
    assert "assemblyai" in models.SPEECH and "speechmatics" in models.SPEECH
    monkeypatch.setitem(models.CONFIG, "ASSEMBLYAI_API_KEY", "aai-secret")
    monkeypatch.setitem(models.CONFIG, "SPEECHMATICS_API_KEY", "sm-secret")
    _, aai_hdr = models.address("assemblyai")
    assert aai_hdr == {"Authorization": "aai-secret"}  # no Bearer prefix
    _, sm_hdr = models.address("speechmatics")
    assert sm_hdr == {"Authorization": "Bearer sm-secret"}
    assert isinstance(voice.service("assemblyai:universal-3-6-pro"), voice.AssemblyAISTT)
    assert isinstance(voice.service("speechmatics:enhanced"), voice.SpeechmaticsSTT)
    assert voice.cloud_tts_provider("aai:aai-kyla") == "assemblyai"
    assert voice.cloud_tts_provider("sm:sarah") == "speechmatics"
    assert voice.voice_title("aai:aai-kyla") == "Kyla"
    assert voice.voice_title("sm:sarah") == "Sarah"
    import numpy as np
    pcm, sr = voice._decode_wav(voice._wav(np.zeros(1600, "float32")))
    assert sr == voice.RATE and len(pcm) == 1600

    # 3. Custom prompt & system override save/load/clear
    monkeypatch.setattr(models, "CUSTOM_PROMPT", tmp_path / "custom_instructions.txt")
    monkeypatch.setattr(models, "SYSTEM_OVERRIDE", tmp_path / "system_prompt_override.txt")
    assert models.load_custom_prompt() == ""
    models.save_custom_prompt("Always confirm before closing tabs.")
    assert models.load_custom_prompt() == "Always confirm before closing tabs."
    models.save_custom_prompt("")
    assert models.load_custom_prompt() == ""
    models.save_system_override("Custom system {coords}")
    assert models.load_system_override() == "Custom system {coords}"
    models.save_system_override("")
    assert models.load_system_override() == ""

    # 4. OnPC & Kokoro unload
    pc = voice.OnPC()
    pc._net = ("fake", "fake", {})
    assert pc.loaded()
    pc.unload()
    assert not pc.loaded()
    ko = natural.Kokoro()
    ko._net = object()
    ko.ready = True
    assert ko.loaded()
    ko.unload()
    assert not ko.loaded() and not ko.ready


def test_deepgram_stt_and_tts(monkeypatch):
    from zerodive import voice

    assert "deepgram" in models.SPEECH
    assert models.TITLES["deepgram"] == "Deepgram"
    monkeypatch.setitem(models.CONFIG, "DEEPGRAM_API_KEY", "dg-secret")
    url, hdr = models.address("deepgram")
    assert url == "https://api.deepgram.com/v1"
    assert hdr == {"Authorization": "Token dg-secret"}
    svc = voice.service("deepgram:nova-3")
    assert isinstance(svc, voice.DeepgramSTT)
    assert svc.model == "nova-3"
    assert voice.services("deepgram:nova-3")["careful"].provider == "deepgram"
    assert voice.cloud_tts_provider("dg:aura-2-thalia-en") == "deepgram"
    assert voice.voice_title("dg:aura-2-thalia-en") == "Thalia"
