"""Tests for GUI-managed settings (.env persistence without manual editing) and frozen asset resolution."""
from __future__ import annotations

from sightline import look, models


def test_save_and_unset_env(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    monkeypatch.setattr(models, "ENV", env_file)
    monkeypatch.setattr(models, "CONFIG", {})
    models.save_env("SIGHTLINE_VISION", "always")
    assert models.CONFIG["SIGHTLINE_VISION"] == "always"
    assert "SIGHTLINE_VISION=always" in env_file.read_text(encoding="utf-8")

    models.save_env("SIGHTLINE_API_KEY", "sk-test-123")
    assert models.CONFIG["SIGHTLINE_API_KEY"] == "sk-test-123"

    models.unset_env("SIGHTLINE_API_KEY")
    assert "SIGHTLINE_API_KEY" not in models.CONFIG
    assert "SIGHTLINE_API_KEY" not in env_file.read_text(encoding="utf-8")
    assert "SIGHTLINE_VISION=always" in env_file.read_text(encoding="utf-8")


def test_bundle_assets_exist():
    assert (models.BUNDLE / "sightline" / "silero_vad_v6.onnx").exists()
    assert (models.BUNDLE / "sightline" / "sightline.ico").exists()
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
    from sightline import updater

    assert updater.is_newer("v1.0.2", "v1.0.1") is True
    assert updater.is_newer("v1.0.1", "v1.0.1") is False
    assert updater.is_newer("v1.0.0", "v1.0.1") is False
    assert updater.is_newer("v1.1.0", "v1.0.9") is True

    payload = b"fake-exe-bytes"
    good_sha = hashlib.sha256(payload).hexdigest()
    assert updater.parse_sha256sums(f"{good_sha}  Sightline.exe\n") == good_sha
    assert updater.parse_sha256sums("notahash Sightline.exe\n") == ""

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
        exe_url="https://github.com/skyzea1/sightline/releases/download/v1.0.9/Sightline.exe",
        sums_url="https://github.com/skyzea1/sightline/releases/download/v1.0.9/SHA256SUMS.txt",
        size=len(payload),
        page_url="https://github.com/skyzea1/sightline/releases/tag/v1.0.9",
    )
    target = tmp_path / "Sightline.exe"
    target.write_bytes(b"old")

    # Valid hash succeeds
    monkeypatch.setattr(updater.httpx, "get", lambda *a, **k: _FakeResp(text=f"{good_sha}  Sightline.exe\n"))
    monkeypatch.setattr(updater.httpx, "stream", lambda *a, **k: _FakeResp(data=payload))
    staged = updater.download_and_verify(info, target)
    assert staged.read_bytes() == payload

    # Tampered hash is rejected and staged file removed
    bad_sha = "0" * 64
    monkeypatch.setattr(updater.httpx, "get", lambda *a, **k: _FakeResp(text=f"{bad_sha}  Sightline.exe\n"))
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        updater.download_and_verify(info, target)
    assert not staged.exists()


def test_fireworks_levels_official():
    assert models.levels_of("fireworks", "accounts/fireworks/models/deepseek-v4") == ["none", "low", "medium", "high", "xhigh", "max"]
    assert models.PROVIDERS["fireworks"].extra == {"reasoning_effort": "none"}
    assert look.INFO in look._APPLE


def test_updater_clean_env():
    import os
    from sightline import updater

    dirty = {
        "_MEIPASS2": r"C:\Temp\_MEI000026e82",
        "_PYI_ARCHIVE_FILE": r"C:\Sightline.exe",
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
    from sightline import natural, voice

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
    from sightline import voice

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


def test_no_undefined_globals_in_core_modules():
    import ast
    import builtins
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "sightline"
    for fname in ("bg_win.py", "cache.py", "secrets.py", "models.py", "natural.py", "voice.py", "app.py", "panel.py", "updater.py"):
        src_text = (root / fname).read_text(encoding="utf-8")
        tree = ast.parse(src_text, fname)
        mod = set(dir(builtins)) | {"__file__", "__name__", "__doc__", "__package__", "__spec__"}

        def collect_defs(stmts):
            s = set()
            for n in stmts:
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    s.add(n.name)
                elif isinstance(n, ast.Import):
                    for a in n.names:
                        s.add(a.asname or a.name.split(".")[0])
                elif isinstance(n, ast.ImportFrom):
                    for a in n.names:
                        s.add(a.asname or a.name)
                elif isinstance(n, ast.Assign):
                    for t in n.targets:
                        for x in ast.walk(t):
                            if isinstance(x, ast.Name):
                                s.add(x.id)
                elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name):
                    s.add(n.target.id)
                elif isinstance(n, ast.Try):
                    for h in n.handlers:
                        if h.name:
                            s.add(h.name)
                    s |= collect_defs(n.body + n.orelse + n.finalbody + [x for h in n.handlers for x in h.body])
                elif isinstance(n, (ast.If, ast.While)):
                    s |= collect_defs(n.body + n.orelse)
            return s

        mod |= collect_defs(tree.body)
        undef = []

        def walk_scope(node, visible):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                loc = set(visible)
                for a in node.args.posonlyargs + node.args.args + node.args.kwonlyargs:
                    loc.add(a.arg)
                if node.args.vararg:
                    loc.add(node.args.vararg.arg)
                if node.args.kwarg:
                    loc.add(node.args.kwarg.arg)

                def bind(n):
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n is not node:
                        loc.add(n.name)
                        return
                    if isinstance(n, ast.Import):
                        for a in n.names:
                            loc.add(a.asname or a.name.split(".")[0])
                    elif isinstance(n, ast.ImportFrom):
                        for a in n.names:
                            loc.add(a.asname or a.name)
                    elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                        loc.add(n.id)
                    elif isinstance(n, ast.ExceptHandler) and n.name:
                        loc.add(n.name)
                    elif isinstance(n, ast.NamedExpr):
                        loc.add(n.target.id)
                    for c in ast.iter_child_nodes(n):
                        bind(c)

                bind(node)
                for a in node.args.defaults + [x for x in node.args.kw_defaults if x]:
                    walk_scope(a, visible)
                for d in node.decorator_list:
                    walk_scope(d, visible)
                for st in node.body:
                    walk_scope(st, loc)
                return
            if isinstance(node, ast.Lambda):
                loc = set(visible)
                for a in node.args.posonlyargs + node.args.args + node.args.kwonlyargs:
                    loc.add(a.arg)
                if node.args.vararg:
                    loc.add(node.args.vararg.arg)
                if node.args.kwarg:
                    loc.add(node.args.kwarg.arg)
                for a in node.args.defaults + [x for x in node.args.kw_defaults if x]:
                    walk_scope(a, visible)
                walk_scope(node.body, loc)
                return
            if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
                loc = set(visible)
                for g in node.generators:
                    walk_scope(g.iter, loc)
                    for x in ast.walk(g.target):
                        if isinstance(x, ast.Name):
                            loc.add(x.id)
                    for cond in g.ifs:
                        walk_scope(cond, loc)
                if isinstance(node, ast.DictComp):
                    walk_scope(node.key, loc)
                    walk_scope(node.value, loc)
                else:
                    walk_scope(node.elt, loc)
                return
            if isinstance(node, ast.ClassDef):
                for b in node.bases:
                    walk_scope(b, visible)
                for st in node.body:
                    walk_scope(st, visible)
                return
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                if node.id not in visible:
                    undef.append(f"{fname}:{node.lineno}: {node.id}")
                return
            for c in ast.iter_child_nodes(node):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and c is node.returns:
                    continue
                if isinstance(node, ast.arg) and c is node.annotation:
                    continue
                if isinstance(node, ast.AnnAssign) and c is node.annotation:
                    continue
                walk_scope(c, visible)

        for st in tree.body:
            walk_scope(st, mod)
        assert not undef, f"Undefined names found: {undef}"


def test_updater_versioned_portable_asset(tmp_path, monkeypatch):
    import hashlib
    from pathlib import Path
    from sightline import updater

    class _FakeResp:
        def __init__(self, json_data=None, text="", data=b""):
            self._json = json_data
            self.text = text
            self._data = data
            self.status_code = 200
            self.headers = {"content-length": str(len(data))}

        def raise_for_status(self):
            pass

        def json(self):
            return self._json

        def iter_bytes(self, chunk_size=1024):
            yield self._data

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

    payload = b"MZ-PORTABLE-TEST"
    good_sha = hashlib.sha256(payload).hexdigest()
    rel_json = {
        "tag_name": "v1.0.8",
        "html_url": "https://github.com/skyzea1/sightline/releases/tag/v1.0.8",
        "body": "Notes",
        "assets": [
            {"name": "Sightline-v1.0.8-Setup.exe", "size": 999, "browser_download_url": "https://github.com/skyzea1/sightline/releases/download/v1.0.8/Sightline-v1.0.8-Setup.exe"},
            {"name": "Sightline-v1.0.8-Portable.exe", "size": len(payload), "browser_download_url": "https://github.com/skyzea1/sightline/releases/download/v1.0.8/Sightline-v1.0.8-Portable.exe"},
            {"name": "SHA256SUMS.txt", "size": 120, "browser_download_url": "https://github.com/skyzea1/sightline/releases/download/v1.0.8/SHA256SUMS.txt"},
        ],
    }
    monkeypatch.setattr(updater.httpx, "get", lambda url, **k: _FakeResp(json_data=rel_json) if "api.github.com" in url else _FakeResp(text=f"{good_sha}  Sightline-v1.0.8-Portable.exe\n"))
    monkeypatch.setattr(updater.httpx, "stream", lambda *a, **k: _FakeResp(data=payload))
    info = updater.check()
    assert info.exe_name == "Sightline-v1.0.8-Portable.exe"
    staged = updater.download_and_verify(info, tmp_path / "Sightline.exe")
    assert staged.read_bytes() == payload


def test_stats_popover_placement_and_alignment():
    from sightline.app import App

    screen = (0, 0, 1920, 1080)
    card_left, card_top, card_wide, card_high, stats_high = 700, 60, 420, 640, 34
    mid_cx = card_left + card_wide // 2

    # 1. Session statistics opens below panel, left-aligned with panel left edge
    x1, y1, f1 = App._place_stats_pop("perf", 296, 140, card_left, card_top, card_wide, card_high, stats_high, mid_cx, screen, gap=7)
    assert x1 == card_left
    assert y1 == card_top + card_high + 7
    assert f1 is False

    # 2. Token usage opens below panel, centered under center pill within panel bounds
    x2, y2, f2 = App._place_stats_pop("tok", 276, 160, card_left, card_top, card_wide, card_high, stats_high, mid_cx, screen, gap=7)
    assert x2 == round(mid_cx - 276 / 2)
    assert card_left <= x2 <= card_left + card_wide - 276
    assert y2 == card_top + card_high + 7
    assert f2 is False

    # 3. Context used opens below panel, right-aligned with panel right edge
    x3, y3, f3 = App._place_stats_pop("ctx", 292, 150, card_left, card_top, card_wide, card_high, stats_high, mid_cx, screen, gap=7)
    assert x3 == card_left + card_wide - 292
    assert y3 == card_top + card_high + 7
    assert f3 is False

    # 4. Screen-edge fallback flips above footer only when space below is insufficient
    x4, y4, f4 = App._place_stats_pop("ctx", 292, 150, card_left, 400, card_wide, 620, stats_high, mid_cx, screen, gap=7)
    assert f4 is True
    assert y4 == 400 + 620 - stats_high - 150 - 7


def test_version_rollover_policy():
    from sightline import updater

    assert updater.is_valid_version("v0.9.9")
    assert updater.is_valid_version("v1.0.9")
    assert updater.is_valid_version("v10.0.0")
    assert not updater.is_valid_version("v1.0.10")
    assert not updater.is_valid_version("v1.10.0")
    assert not updater.is_valid_version("v01.0.0")
    assert updater.next_version("v0.9.9") == "v1.0.0"
    assert updater.next_version("v1.0.9") == "v1.1.0"
    assert updater.next_version("v1.9.9") == "v2.0.0"
    assert updater.next_version("v3.9.9") == "v4.0.0"
    assert updater.next_version("v9.9.9") == "v10.0.0"


def test_v110_lazy_ram_and_cursor_restore(monkeypatch):
    from sightline import eyes, hands, overlay

    # 1. Overlay and ControlReader must NOT spawn child processes on __init__ (0 idle RAM)
    ov = overlay.Overlay()
    assert ov._proc is None
    ov.trail(10, 20)
    assert ov._proc is None  # trail alone does not spawn overlay process
    ov.close()

    cr = eyes.ControlReader()
    assert cr._proc is None
    cr.close()

    # 2. Screen does not eagerly create dxcam on __init__ and release_buffers clears frames
    sc = eyes.Screen()
    assert sc._cam is None and not sc._cam_tried
    sc._last = object()
    sc.shown = object()
    sc.release_buffers()
    assert sc._last is None and sc.shown is None

    # 3. Hands restores cursor by default (does not strand mouse pointer after clicks)
    h = hands.Hands(watch_user=False)
    assert h.restore_cursor is True


def test_v111_chat_history_and_effective_foreground(tmp_path, monkeypatch):
    from sightline import hands, live

    # 1. Persistent chat history save / list / load / delete
    monkeypatch.setattr(models, "CHATS_DIR", tmp_path / "chats")
    assert models.list_chat_history() == []
    cid = models.save_chat_history(
        "20261230-120000",
        [("you", "open youtube"), ("sightline", "Opened YouTube.")],
        [{"task": "open youtube", "status": "done", "answer": "Opened YouTube.", "did": ["open Edge"]}],
        {"turns": 1, "steps": 2},
    )
    assert cid == "20261230-120000"
    listed = models.list_chat_history()
    assert len(listed) == 1 and listed[0]["title"] == "open youtube" and listed[0]["count"] == 1
    loaded = models.load_chat_history(cid)
    assert loaded and loaded["turns"][0]["task"] == "open youtube"
    models.delete_chat_history(cid)
    assert models.list_chat_history() == []

    # 2. Observer._effective_foreground ignores Sightline's own windows (OWN_PIDS)
    class _FakeWin:
        def __init__(self, hwnd):
            self.hwnd = hwnd

    monkeypatch.setattr(live.desktop, "foreground", lambda: 100)
    monkeypatch.setattr(live.desktop, "OWN_PIDS", {999})
    monkeypatch.setattr(live.desktop, "pid_of", lambda h: 999 if h == 100 else 123)
    monkeypatch.setattr(live.desktop, "windows", lambda: [_FakeWin(200)])
    assert live.PendingFrame._effective_foreground() == 200

    # 3. Hands._notice ignores cursor delta during own snap-back warp grace window
    h = hands.Hands(watch_user=False)
    h._known = (10, 10)
    h._own_warp_until = __import__("time").perf_counter() + 1.0
    monkeypatch.setattr(hands.desktop, "cursor", lambda: (500, 500))
    h._notice()
    assert h._known == (500, 500)
    assert h._moving_until == 0.0


def test_v112_tts_decoding_and_model_aware_reasoning(monkeypatch):
    import struct
    import numpy as np
    from sightline import voice

    # 1. Streaming WAV with 0xFFFFFFFF data length (Deepgram/Speechmatics/AssemblyAI) decodes cleanly!
    samples = (np.linspace(-0.5, 0.5, 240, dtype="float32") * 32767).astype("<i2").tobytes()
    fmt_chunk = b"fmt " + struct.pack("<IHHIIHH", 16, 1, 1, 24000, 48000, 2, 16)
    data_chunk = b"data" + struct.pack("<I", 0xFFFFFFFF) + samples
    streaming_wav = b"RIFF" + struct.pack("<I", 0xFFFFFFFF) + b"WAVE" + fmt_chunk + data_chunk
    arr, rate = voice._decode_wav(streaming_wav)
    assert rate == 24000 and len(arr) == 240

    # 2. Raw 16-bit PCM fallback (no RIFF header) decodes cleanly!
    arr2, rate2 = voice._decode_wav(samples, default_rate=16000, content_type="audio/pcm")
    assert rate2 == 16000 and len(arr2) == 240

    # 3. AssemblyAI TTS sends "container": "wav" (NOT "response_format")
    captured = {}

    class _FakeResp:
        status_code = 200
        content = streaming_wav
        headers = {"content-type": "audio/wav"}
        text = ""

    monkeypatch.setitem(models.CONFIG, "ASSEMBLYAI_API_KEY", "aai-test")
    monkeypatch.setattr(__import__("httpx"), "post", lambda url, **kw: (captured.update(url=url, kw=kw) or _FakeResp()))
    out_arr, out_rate = voice.synthesize_cloud_tts("Hello", "aai:aai-ernest")
    assert captured["kw"]["json"]["container"] == "wav"
    assert "response_format" not in captured["kw"]["json"]
    assert out_rate == 24000 and len(out_arr) == 240

    # 4. Model-aware reasoning levels: non-reasoning models get [], reasoning models get their true ladder
    assert models.levels_of("openai", "gpt-4o") == []
    assert models.levels_of("openai", "gpt-4.1") == []
    assert models.levels_of("openai", "o3-mini") == ["low", "medium", "high"]
    assert models.levels_of("groq", "llama-3.3-70b-versatile") == []
    assert models.levels_of("groq", "deepseek-r1-distill-llama-70b") == ["none", "low", "medium", "high"]
    assert models.levels_of("fireworks", "accounts/fireworks/models/llama-v3p3-70b-instruct") == []
    assert models.levels_of("fireworks", "accounts/fireworks/models/deepseek-v4") == ["none", "low", "medium", "high", "xhigh", "max"]

    # 5. Model.__init__ preserves explicit empty [] levels from live API metadata (non-reasoning model)
    monkeypatch.setitem(models.CONFIG, "FIREWORKS_API_KEY", "fw-test")
    m = models.Model("fireworks:accounts/fireworks/models/deepseek-v4", "", known={"title": "Test", "levels": []})
    assert m.levels == []
    m.close()


def test_v113_entry_allows_click_edit_and_up_down():
    from types import SimpleNamespace
    from sightline.app import App

    class _FakeEntry:
        def __init__(self, text):
            self._t = text
        def get(self):
            return self._t

    fake = SimpleNamespace(
        entry=_FakeEntry("line one\nline two"),
        busy=False,
        waiting="",
        screen_reader=True,
        _editing_click=False,
        _type_here=lambda: None,
        _type_meanwhile=lambda: None,
    )
    ev = SimpleNamespace(widget=fake.entry, x_root=10, y_root=10)
    # Clicking inside non-empty entry returns None so tk.Text moves caret to clicked spot
    assert App._grab(fake, ev) is None
    assert fake._editing_click is True
    assert App._drag(fake, ev) is None
    assert App._dropped(fake, ev) is None
    assert fake._editing_click is False
    # Up/Down arrows return None when entry has text so cursor moves between lines
    assert App._read_chat(fake, -1) is None


def test_v114_background_multitasking_tab_focus_and_status_clip(monkeypatch):
    import time
    from types import SimpleNamespace
    from sightline import app as app_mod, eyes as eyes_mod, hands as hands_mod, models, runner as runner_mod, script

    # Fake windows: pinned browser (hwnd=200) in background while user is working in Antigravity (hwnd=900)
    win_edge = SimpleNamespace(hwnd=200, title="Other Tab - Microsoft Edge", exe="msedge.exe", cls="Chrome_WidgetWin_1", rect=(0, 0, 1200, 800), pid=222)
    win_ag = SimpleNamespace(hwnd=900, title="Antigravity", exe="antigravity.exe", cls="Chrome_WidgetWin_1", rect=(400, 0, 1600, 900), pid=999)

    ctrl_tel = eyes_mod.Control(id=41, role="edit", name="Telephone:", rect=(100, 400, 300, 430), value="", key=(42, 41), hwnd=200)
    ctrl_sub = eyes_mod.Control(id=42, role="button", name="Submit", rect=(100, 450, 180, 480), value="", key=(42, 42), hwnd=200)
    ctrl_tab = eyes_mod.Control(id=5, role="tab", name="Form Autofill Demo: Basic @autocomplete", rect=(20, 10, 220, 40), value="", key=(42, 5), hwnd=200)

    state = {"tel": "", "submitted": False, "activated": [], "invoked": []}

    class _FakeEyes:
        def scene(self, timeout=0.6, hwnd=0):
            w = win_edge if hwnd == 200 else win_ag
            if w.hwnd == 200:
                t_ctrl = eyes_mod.Control(id=41, role="edit", name="Telephone:", rect=(100, 400, 300, 430), value=state["tel"], key=(42, 41), hwnd=200)
                s_ctrl = eyes_mod.Control(id=42, role="button", name="Submit", rect=(100, 450, 180, 480), value="done" if state["submitted"] else "", key=(42, 42), hwnd=200)
                return eyes_mod.Scene(win_edge, [ctrl_tab, t_ctrl, s_ctrl], False, True, time.perf_counter())
            return eyes_mod.Scene(win_ag, [], False, True, time.perf_counter())

        def set_value(self, c, text):
            assert c.hwnd == 200
            state["tel"] = text
            return True

        def invoke_control(self, c, x=-1, y=-1):
            state["invoked"].append(c.name)
            if c.name == "Submit":
                state["submitted"] = True
            return True

    h = hands_mod.Hands(watch_user=False)
    # Simulate active user mouse + keyboard activity in Antigravity!
    h._until = time.perf_counter() + 30.0
    h._moving_until = time.perf_counter() + 30.0
    h.meddled = True
    monkeypatch.setitem(models.CONFIG, "SIGHTLINE_CURSOR_MODE", "keep")
    monkeypatch.setattr(runner_mod.desktop, "foreground", lambda: 900)
    monkeypatch.setattr(runner_mod.desktop, "exists", lambda hw: hw in (200, 900))
    monkeypatch.setattr(runner_mod.desktop, "shown", lambda hw: hw in (200, 900))
    monkeypatch.setattr(runner_mod.desktop, "windows", lambda minimized=False: [win_ag, win_edge])
    monkeypatch.setattr(runner_mod.desktop, "activate", lambda hw, *a, **k: state["activated"].append(hw) or True)
    monkeypatch.setattr(runner_mod.desktop, "title", lambda hw: "Form Autofill Demo: Basic @autocomplete" if hw == 200 else "Antigravity")
    monkeypatch.setattr(runner_mod.desktop, "pid_of", lambda hw: 222 if hw == 200 else 999)
    monkeypatch.setattr(runner_mod.desktop, "exe_of", lambda pid: "msedge.exe" if pid == 222 else "antigravity.exe")

    def _no_confirm(q):
        raise AssertionError(f"unexpected confirm prompt: {q}")
    r = runner_mod.Runner(_FakeEyes(), h, confirm=_no_confirm)
    r.task = "fill up this form and then open yt and play 1st vid"

    # 1. focus resolves inactive browser TabItem even though Edge's window title is "Other Tab - Microsoft Edge"
    res_focus = r.run(script.parse('focus "Form Autofill Demo: Basic @autocomplete"'))
    assert res_focus.status == "ok"
    assert r.pinned_hwnd == 200
    assert "Form Autofill Demo: Basic @autocomplete" in state["invoked"]
    assert state["activated"] == []  # ZERO SetForegroundWindow calls!

    # 2. Cursorless type #41 completes on pinned background HWND while user mouse/keyboard is active!
    r.seen = r._scene()
    res_type = r.run(script.parse('type #41 "555-123-4567"'))
    assert res_type.status == "ok"
    assert state["tel"] == "555-123-4567"
    assert not res_type.taken  # ZERO "user took the mouse or keyboard"!
    assert state["activated"] == []  # ZERO SetForegroundWindow calls!

    # 3. Clean transition from final form field to click Submit without hanging in "Waiting for your input"!
    res_sub = r.run(script.parse('click #42'))
    assert res_sub.status == "ok"
    assert state["submitted"] is True
    assert not res_sub.taken
    assert state["activated"] == []

    # 4. Status pill text clipping never overflows available width
    clipped = app_mod.App._clip_text("Waiting for your input to finish", 120, lambda s: len(s) * 8)
    assert clipped.endswith("\u2026") and len(clipped) * 8 <= 120


def test_v115_prompt_caching_context_compaction_and_tray():
    import json
    from types import SimpleNamespace
    from sightline import app as app_mod, cache

    # 1. Prefix byte-stability & redundant screen suppression across consecutive steps
    hist = cache.ConversationHistory()
    system = "Static Sightline system prompt. No volatile timestamps or window titles."
    s1_screen = "Window: Edge\n" + "\n".join(f"#{i} button Item {i}" for i in range(40))
    assert hist.dedup_screen(s1_screen) == s1_screen
    hist.append_turn(f"Task: fill form\nScreen now:\n{s1_screen}", 'type #1 "Alice"')
    prefix_after_t1 = cache.deterministic_json([{"role": "system", "content": system}, *hist.messages])

    # Step 2: identical screen returns short unchanged marker instead of full UIA tree
    assert hist.dedup_screen(s1_screen) == cache.UNCHANGED_SCREEN_MARKER
    hist.append_turn("Done so far:\n+ type #1\nScreen now:\n" + cache.UNCHANGED_SCREEN_MARKER, 'type #2 "Bob"')

    # Prefix [system, t1_user, t1_assistant] is byte-for-byte identical on step 2 -> step 3
    prefix_before_t3 = cache.deterministic_json([{"role": "system", "content": system}, *hist.messages[:2]])
    assert prefix_after_t1 == prefix_before_t3

    # Deterministic JSON sorting
    assert cache.deterministic_json({"b": 1, "a": 2}) == cache.deterministic_json({"a": 2, "b": 1})

    # 2. cache_adapter per-protocol wire hints + custom clean default
    base_body = {
        "model": "m",
        "messages": [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "u1"},
            {"role": "assistant", "content": "a1"},
            {"role": "user", "content": "u2"},
        ],
    }
    # Fireworks: x-session-affinity header, NO cache_control
    fw_body, fw_hdr = cache.cache_adapter("fireworks", "accounts/fireworks/models/deepseek-v3", "https://api.fireworks.ai/inference/v1", base_body, session_id="abc123")
    assert fw_hdr == {"x-session-affinity": "sightline-abc123"}
    assert "cache_control" not in cache.deterministic_json(fw_body)

    # Anthropic: cache_control on system + penultimate message (messages[-2])
    an_body, an_hdr = cache.cache_adapter("anthropic", "claude-sonnet-4-5", "https://api.anthropic.com/v1", base_body, session_id="abc123")
    assert an_hdr == {}
    assert an_body["messages"][0]["content"][0]["cache_control"] == {"type": "ephemeral"}
    assert an_body["messages"][-2]["content"][0]["cache_control"] == {"type": "ephemeral"}
    assert isinstance(an_body["messages"][-1]["content"], str)

    # OpenRouter: cache_control ONLY for anthropic/* models
    or_claude, or_ch = cache.cache_adapter("openrouter", "anthropic/claude-sonnet-4.5", "https://openrouter.ai/api/v1", base_body, session_id="abc123")
    assert or_ch == {} and or_claude["messages"][0]["content"][0]["cache_control"] == {"type": "ephemeral"}
    or_ds, or_dh = cache.cache_adapter("openrouter", "deepseek/deepseek-v4.1-flash", "https://openrouter.ai/api/v1", base_body, session_id="abc123")
    assert or_dh == {} and "cache_control" not in cache.deterministic_json(or_ds)

    # OpenAI: prompt_cache_key
    oa_body, oa_hdr = cache.cache_adapter("openai", "gpt-5", "https://api.openai.com/v1", base_body, session_id="abc123")
    assert oa_hdr == {} and oa_body.get("prompt_cache_key") == "sightline-abc123"

    # DeepSeek, Gemini, Moonshot, Groq, Custom (Ollama/LM Studio/vLLM): clean payload, zero extra headers/fields
    for prov, url in (
        ("deepseek", "https://api.deepseek.com"),
        ("gemini", "https://generativelanguage.googleapis.com/v1beta/openai"),
        ("moonshot", "https://api.moonshot.ai/v1"),
        ("groq", "https://api.groq.com/openai/v1"),
        ("ollama", "http://127.0.0.1:11434/v1"),
        ("lmstudio", "http://127.0.0.1:1234/v1"),
        ("custom", "https://my-relay.example.com/v1"),
    ):
        cb, ch = cache.cache_adapter(prov, "some-model", url, base_body, session_id="abc123")
        assert ch == {}, f"{prov} added unexpected headers: {ch}"
        assert cb == base_body, f"{prov} mutated clean body"

    # Multi-provider custom schema supports per-provider cache_mode
    cfg = {"SIGHTLINE_CUSTOM_PROVIDERS": json.dumps([
        {"name": "Local vLLM", "base_url": "http://localhost:8000/v1", "api_key": "", "cache_mode": "clean"},
        {"name": "Anthropic Relay", "base_url": "https://relay.example.com/v1", "api_key": "k", "cache_mode": "anthropic"},
    ])}
    assert cache.active_custom_cache_mode(cfg, "http://localhost:8000/v1") == "clean"
    assert cache.active_custom_cache_mode(cfg, "https://relay.example.com/v1") == "anthropic"

    # 3. Universal cache telemetry normalizer (all 6 usage fields + Fireworks header)
    assert cache.normalize_cached_tokens({"prompt_tokens_details": {"cached_tokens": 12345}}) == 12345
    assert cache.normalize_cached_tokens({"prompt_cache_hit_tokens": 23456}) == 23456
    assert cache.normalize_cached_tokens({"cache_read_input_tokens": 34567}) == 34567
    assert cache.normalize_cached_tokens({"cachedContentTokenCount": 45678}) == 45678
    assert cache.normalize_cached_tokens({"cached_tokens": 56789}) == 56789
    assert cache.normalize_cached_tokens({"cachedInputTokens": 67890}) == 67890
    assert cache.normalize_cached_tokens({}, {"Fireworks-Cached-Prompt-Tokens": "78901"}) == 78901

    # 4. Auto context-window resolution + output headroom
    assert cache.extract_model_context({"context_length": 262144}) == 262144
    assert cache.extract_model_context({"max_model_len": 131072}) == 131072
    assert cache.extract_model_context({"num_ctx": 65536}) == 65536
    assert cache.resolve_context_window("gemini", "gemini-2.5-flash") == 1_048_576
    assert cache.resolve_context_window("anthropic", "claude-sonnet-4-5") == 200_000
    disp, eff, is_auto = cache.resolve_memory_limit(200_000, "auto")
    assert is_auto is True and disp == 200_000 and eff == 200_000 - 16_384
    disp_s, eff_s, _ = cache.resolve_memory_limit(32_000, "")
    assert disp_s == 32_000 and eff_s == 32_000 - 3_200

    # 5. Batch compaction triggers ONLY at >= 80% high-water mark, never mutates history below it
    chist = cache.ConversationHistory()
    for i in range(8):
        chist.append_turn(f"Task: step {i}\nScreen now:\n" + ("x" * 4800), f"click #{i}")
    snap_before = cache.deterministic_json(chist.messages)
    # Budget 13,000 -> 80% is 10,400; current ~9,600 tokens (~74%) -> MUST NOT compact!
    assert chist.maybe_compact(system, "next", budget=13_000) is None
    assert cache.deterministic_json(chist.messages) == snap_before
    # Budget 10,000 -> 80% is 8,000; current ~9,600 tokens (>= 80%) -> MUST run ONE batch compaction!
    res = chist.maybe_compact(system, "next", budget=10_000, keep_turns=4)
    assert res is not None
    assert res.after_tokens < res.before_tokens
    assert res.note.startswith("Compacted history:") and "->" in res.note
    assert "<compacted_history>" in chist.messages[0]["content"]
    # Kept 1 compacted pair + 4 recent turns (8 msgs) = 10 messages total
    assert len(chist.messages) == 10
    assert chist.messages[-1]["content"] == "click #7"

    # 6. Clicking X minimizes to tray when tray exists, without calling quit()
    called = {"toggle": 0, "quit": 0}
    fake_app = SimpleNamespace(
        tray=object(),
        bar_hidden=False,
        toggle_bar=lambda: called.__setitem__("toggle", called["toggle"] + 1),
        quit=lambda: called.__setitem__("quit", called["quit"] + 1),
    )
    app_mod.App.hide_to_tray(fake_app)
    assert called == {"toggle": 1, "quit": 0}


def test_v116_dpapi_secrets_ghost_cursor_and_release_notes(tmp_path, monkeypatch):
    import importlib.util
    from pathlib import Path
    from types import SimpleNamespace
    from sightline import eyes as eyes_mod, hands as hands_mod, models, runner as runner_mod, script, secrets

    # 1. Encrypted DPAPI vault round-trip + seamless plaintext .env migration & stripping
    env_file = tmp_path / ".env"
    vault_file = secrets.vault_for(env_file)
    env_file.write_text(
        "SIGHTLINE_VISION=auto\n"
        "OPENAI_API_KEY=sk-proj-supersecret123456\n"
        "FIREWORKS_API_KEY=fw_live_abcdef987654321\n"
        "SIGHTLINE_BASE_URL=https://example.com/v1\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("SIGHTLINE_ENV_PLAINTEXT", raising=False)
    monkeypatch.setattr(models, "ENV", env_file)
    monkeypatch.setattr(models, "CONFIG", {})
    models.load_env(env_file)

    assert models.CONFIG["OPENAI_API_KEY"] == "sk-proj-supersecret123456"
    assert models.CONFIG["FIREWORKS_API_KEY"] == "fw_live_abcdef987654321"
    assert models.CONFIG["SIGHTLINE_VISION"] == "auto"
    # Plaintext secrets must be stripped from .env and stored encrypted in secrets.dpapi
    env_after = env_file.read_text(encoding="utf-8")
    assert "sk-proj-supersecret123456" not in env_after
    assert "fw_live_abcdef987654321" not in env_after
    assert "SIGHTLINE_VISION=auto" in env_after
    assert vault_file.exists()
    vault_raw = vault_file.read_text(encoding="utf-8")
    assert "sk-proj-supersecret123456" not in vault_raw
    assert ("dpapi:" in vault_raw) or ("vault600:" in vault_raw)

    # save_env & unset_env route secret keys through encrypted vault only
    models.save_env("ANTHROPIC_API_KEY", "sk-ant-secretvalue999888")
    assert models.CONFIG["ANTHROPIC_API_KEY"] == "sk-ant-secretvalue999888"
    assert "sk-ant-secretvalue999888" not in env_file.read_text(encoding="utf-8")
    models.unset_env("ANTHROPIC_API_KEY")
    assert "ANTHROPIC_API_KEY" not in models.CONFIG
    assert "ANTHROPIC_API_KEY" not in secrets.load_vault(vault_file)

    # 2. Universal secret redaction in logs, error messages, and nested dicts
    raw_log = "Request failed Authorization: Bearer sk-proj-supersecret123456 key=fw_live_abcdef987654321 AIzaSyD1234567890abcdefghij"
    redacted = secrets.redact_secrets(raw_log, ["sk-proj-supersecret123456", "fw_live_abcdef987654321"])
    assert "sk-proj-supersecret123456" not in redacted
    assert "fw_live_abcdef987654321" not in redacted
    assert "AIzaSyD1234567890abcdefghij" not in redacted
    assert "[REDACTED]" in redacted
    red_obj = secrets.redact_obj({"OPENAI_API_KEY": "raw-val", "msg": "err sk-proj-supersecret123456"}, ["sk-proj-supersecret123456"])
    assert red_obj["OPENAI_API_KEY"] == "[REDACTED]" and "supersecret" not in red_obj["msg"]

    # 3. Click-through virtual ghost cursor fires in UIA mode when On (default) and is silent when Off
    ghost_events = []
    fake_overlay = SimpleNamespace(
        ghost=lambda rect, kind="click", x=None, y=None: ghost_events.append((kind, rect, x, y)),
        flash=lambda rect: None,
        marks=lambda items: None,
        trail=lambda x, y: None,
    )
    win = SimpleNamespace(hwnd=500, title="Form Autofill Demo", exe="msedge.exe", cls="Chrome_WidgetWin_1", rect=(0, 0, 1000, 700), pid=555)
    c_edit = eyes_mod.Control(id=10, role="edit", name="Name:", rect=(100, 100, 300, 130), value="", key=(9, 10), hwnd=500)
    c_btn = eyes_mod.Control(id=11, role="button", name="Next", rect=(100, 160, 180, 190), value="", key=(9, 11), hwnd=500)

    class _FakeEyes:
        def scene(self, timeout=0.6, hwnd=0):
            return eyes_mod.Scene(win, [c_edit, c_btn], False, True, 1.0)
        def set_value(self, c, text):
            return True
        def invoke_control(self, c, x=-1, y=-1):
            return True

    monkeypatch.setitem(models.CONFIG, "SIGHTLINE_CURSOR_MODE", "keep")
    monkeypatch.setitem(models.CONFIG, "SIGHTLINE_GHOST_CURSOR", "1")
    monkeypatch.setattr(runner_mod.desktop, "exists", lambda hw: hw == 500)
    monkeypatch.setattr(runner_mod.desktop, "shown", lambda hw: hw == 500)
    monkeypatch.setattr(runner_mod.desktop, "foreground", lambda: 999)
    r = runner_mod.Runner(_FakeEyes(), hands_mod.Hands(watch_user=False), overlay=fake_overlay)
    r.pinned_hwnd = 500
    r.seen = r._scene()
    assert r.run(script.parse('type #10 "Alice"')).status == "ok"
    assert r.run(script.parse('click #11')).status in ("ok", "weak")
    assert [e[0] for e in ghost_events] == ["type", "click"]

    ghost_events.clear()
    monkeypatch.setitem(models.CONFIG, "SIGHTLINE_GHOST_CURSOR", "0")
    assert r.run(script.parse('type #10 "Bob"')).status == "ok"
    assert ghost_events == []

    # 4. Release notes script: rich grouped changelog + inline SHA-256 checksums, zero Downloads/footer boilerplate
    rn_path = Path(__file__).resolve().parents[1] / "scripts" / "release_notes.py"
    spec = importlib.util.spec_from_file_location("release_notes", rn_path)
    rn = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rn)
    sample_cl = "## [v1.1.6] - 2026-12-30\n\n### New Features\n- Virtual ghost cursor\n\n### Security\n- Windows DPAPI vault\n\n## [v1.1.5]\n- Older item\n"
    sample_sha = "aaaa1111  Sightline-v1.1.6-Portable.exe\nbbbb2222  Sightline-v1.1.6-Setup.exe\n"
    notes = rn.build_release_notes("v1.1.6", "v1.1.5", "skyzea1/sightline", sample_cl, sample_sha)
    assert "### New Features" in notes and "### Security" in notes and "Older item" not in notes
    assert "### Checksums (SHA-256)" in notes and "aaaa1111  Sightline-v1.1.6-Portable.exe" in notes
    assert "### Downloads" not in notes
    assert "%LOCALAPPDATA%\\Sightline" not in notes
    assert "https://github.com/skyzea1/sightline/compare/v1.1.5...v1.1.6" in notes


def test_v200_rebrand_clean_and_legacy_migration(tmp_path, monkeypatch):
    import re
    import warnings
    from pathlib import Path
    from sightline import models, secrets

    # 1. Verify branded icons exist and have valid binary signatures
    root_repo = Path(__file__).resolve().parents[1]
    ico = root_repo / "sightline" / "sightline.ico"
    logo = root_repo / "launcher" / "logo.png"
    assert ico.exists() and ico.read_bytes()[:4] == b"\x00\x00\x01\x00"
    assert logo.exists() and logo.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"

    # 2. Verify seamless first-startup migration from legacy %LOCALAPPDATA%\ZeroDive -> %LOCALAPPDATA%\Sightline
    legacy_dir = tmp_path / "ZeroDive"
    new_dir = tmp_path / "Sightline"
    legacy_dir.mkdir()
    (legacy_dir / ".env").write_text("ZERODIVE_VISION=always\nZERODIVE_MEMORY=128000\n", encoding="utf-8")
    (legacy_dir / "window.json").write_text('{"brain":{"model":"openai:gpt-5"}}', encoding="utf-8")
    (legacy_dir / "chats").mkdir()
    (legacy_dir / "chats" / "old.json").write_text('{"id":"old"}', encoding="utf-8")
    # Create a legacy DPAPI vault entry using legacy ZeroDive entropy on Windows (or vault600 on POSIX)
    if hasattr(secrets, "_protect_with"):
        legacy_blob = secrets._protect_with("sk-legacy-migrated-987654", secrets._LEGACY_ENTROPY)
    else:
        legacy_blob = secrets.protect("sk-legacy-migrated-987654")
    (legacy_dir / "secrets.dpapi").write_text(f'{{"OPENAI_API_KEY": "{legacy_blob}"}}\n', encoding="utf-8")

    migrated = models.migrate_legacy_data(new_dir, legacy_dir)
    assert migrated is True
    assert (new_dir / ".env").exists() and (new_dir / "window.json").exists()
    assert (new_dir / "chats" / "old.json").exists()

    monkeypatch.setattr(models, "ENV", new_dir / ".env")
    monkeypatch.setattr(models, "CONFIG", {})
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        models.load_env(new_dir / ".env")
    assert any(issubclass(w.category, DeprecationWarning) for w in caught)
    assert models.CONFIG["SIGHTLINE_VISION"] == "always"
    assert models.CONFIG["SIGHTLINE_MEMORY"] == "128000"
    assert models.CONFIG["OPENAI_API_KEY"] == "sk-legacy-migrated-987654"

    # 3. Leftover brand scan across core code, launcher, installer, scripts & workflows
    leftover_re = re.compile(r"zerodive|zero-dive", re.I)
    allowed_legacy = {
        "sightline/models.py",
        "sightline/secrets.py",
    }
    bad: list[str] = []
    for folder in ("sightline", "launcher", "installer", "scripts", ".github/workflows"):
        base = root_repo / folder
        if not base.exists():
            continue
        for f in base.rglob("*"):
            if not f.is_file() or f.suffix.lower() not in (".py", ".cs", ".cmd", ".iss", ".yml", ".yaml"):
                continue
            rel = f.relative_to(root_repo).as_posix()
            if rel in allowed_legacy:
                continue
            txt = f.read_text(encoding="utf-8", errors="ignore")
            if leftover_re.search(txt):
                bad.append(rel)
    assert bad == [], f"Unexpected legacy ZeroDive references in: {bad}"


def test_v201_structured_tooltips_format():
    from pathlib import Path
    from sightline.panel import Panel

    title, rows = Panel._parse_tip(
        "Mouse cursor:\n"
        "Keep mine: Acts in the background without stealing your mouse.\n"
        "Normal: Visibly moves your mouse cursor."
    )
    assert title == "Mouse cursor:"
    assert rows == [
        ("Keep mine:", "Acts in the background without stealing your mouse."),
        ("Normal:", "Visibly moves your mouse cursor."),
    ]
    # Verify every info= tooltip in panel.py uses the structured multi-line Title:\nKey: Value format
    src = (Path(__file__).resolve().parents[1] / "sightline" / "panel.py").read_text(encoding="utf-8")
    import re
    infos = re.findall(r'info=f?"([^"]+)"', src)
    assert len(infos) >= 18
    for raw in infos:
        parsed_title, parsed_rows = Panel._parse_tip(raw.replace("\\n", "\n"))
        assert parsed_title.endswith(":"), f"Missing title in tooltip: {raw[:60]}"
        assert len(parsed_rows) >= 2 and all(k.endswith(":") and v for k, v in parsed_rows), f"Unstructured tooltip: {raw[:80]}"


def test_v202_mirage_ghost_cursor_glide_and_label_toggle(monkeypatch):
    from types import SimpleNamespace
    from sightline import eyes as eyes_mod, hands as hands_mod, models, overlay as ov_mod, runner as runner_mod, script

    # 1. Verify smooth cubic ease-out glide interpolation between targets
    g = dict(sx=100.0, sy=200.0, tx=500.0, ty=400.0, rect=(480, 380, 520, 420), kind="click", label="Sightline", started=10.0, glide=0.20, fade_at=0.0)
    x0, y0, a0 = ov_mod._ghost_pos(g, 10.0)
    xm, ym, am = ov_mod._ghost_pos(g, 10.10)
    x1, y1, a1 = ov_mod._ghost_pos(g, 10.25)
    assert (x0, y0) == (100.0, 200.0) and a0 < 0
    assert 100.0 < xm < 500.0 and 200.0 < ym < 400.0 and am < 0
    assert (x1, y1) == (500.0, 400.0) and a1 > 0

    # 2. Verify SIGHTLINE_GHOST_LABEL controls the "Sightline" name-tag pill (default On, can toggle Off)
    seen = []
    fake_overlay = SimpleNamespace(
        ghost=lambda rect, kind="click", x=None, y=None, label="Sightline": seen.append((kind, label)),
        ghost_done=lambda: seen.append(("done", "")),
        flash=lambda rect: None,
        marks=lambda items: None,
        trail=lambda x, y: None,
    )
    win = SimpleNamespace(hwnd=600, title="Demo", exe="msedge.exe", cls="Chrome_WidgetWin_1", rect=(0, 0, 1000, 700), pid=666)
    c_btn = eyes_mod.Control(id=1, role="button", name="Next", rect=(100, 100, 180, 130), value="", key=(7, 1), hwnd=600)

    class _FakeEyes:
        def scene(self, timeout=0.6, hwnd=0):
            return eyes_mod.Scene(win, [c_btn], False, True, 1.0)
        def invoke_control(self, c, x=-1, y=-1):
            return True

    monkeypatch.setitem(models.CONFIG, "SIGHTLINE_CURSOR_MODE", "keep")
    monkeypatch.setitem(models.CONFIG, "SIGHTLINE_GHOST_CURSOR", "1")
    monkeypatch.setitem(models.CONFIG, "SIGHTLINE_GHOST_LABEL", "1")
    monkeypatch.setattr(runner_mod.desktop, "exists", lambda hw: hw == 600)
    monkeypatch.setattr(runner_mod.desktop, "shown", lambda hw: hw == 600)
    monkeypatch.setattr(runner_mod.desktop, "foreground", lambda: 999)
    r = runner_mod.Runner(_FakeEyes(), hands_mod.Hands(watch_user=False), overlay=fake_overlay)
    r.pinned_hwnd = 600
    r.seen = r._scene()

    assert r.run(script.parse("click #1")).status in ("ok", "weak")
    assert seen == [("click", "Sightline")]

    seen.clear()
    monkeypatch.setitem(models.CONFIG, "SIGHTLINE_GHOST_LABEL", "0")
    assert r.run(script.parse("click #1")).status in ("ok", "weak")
    assert seen == [("click", "")]


def test_v203_ui_consistency_single_cursor_and_rounded_popups():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    ov = (root / "sightline" / "overlay.py").read_text(encoding="utf-8")
    pan = (root / "sightline" / "panel.py").read_text(encoding="utf-8")
    assert "echo_ptr" not in ov and "0xF8FAFC" not in ov, "Ghost cursor must render ONLY the single stylized violet/cyan pointer (no plain white arrow or double cursor)"
    assert "0x141822" in ov and "0x38BDF8" in ov, "Sightline badge must use dark translucent fill with cyan accent border"
    assert "c.stroke_round(pill_rect" in ov, "Sightline cursor badge must use smooth rounded pill border"
    assert "desktop.round_popup(desktop.handle(w), 0x404044, self.px(12))" in pan, "Tooltips must use native 12px rounded popup matching app design"
    assert (root / "docs" / "UI_GUIDELINES.md").exists()


def test_v204_dual_cursor_printwindow_postmessage_and_strict_mode(monkeypatch):
    import numpy as np
    from types import SimpleNamespace
    from sightline import bg_win, eyes as eyes_mod, hands as hands_mod, models, runner as runner_mod, script

    # 1. PrintWindow capture path is selected for pinned background HWND and maps coordinates to window rect
    fake_rgb = np.full((300, 400, 3), 180, dtype=np.uint8)
    pw_calls = []
    monkeypatch.setattr(bg_win, "capture_window", lambda hw: (pw_calls.append(hw), (fake_rgb, (100, 50, 500, 350), "printwindow"))[1])
    monkeypatch.setattr(eyes_mod, "MAC", False)
    monkeypatch.setattr(eyes_mod.desktop, "foreground", lambda: 999)  # user is in another app
    scr = eyes_mod.Screen.__new__(eyes_mod.Screen)
    scr.count, scr.captured, scr.pointer, scr.shown = 0, 0.0, None, None
    scr.last_capture_source, scr.last_bg_status = "desktop", ""
    img, actual = scr.window_crop(200, (100, 50, 500, 350))
    assert pw_calls == [200]
    assert actual == (100, 50, 500, 350)
    assert img.shape == (300, 400, 3)
    assert scr.last_capture_source == "printwindow"

    # 2. Fallback from UIA -> PostMessageW client-coord clicking with ZERO SetCursorPos / SendInput / SetForegroundWindow
    events = {"post_click": [], "post_type": [], "post_scroll": [], "activate": [], "phys_click": [], "needs_focus": []}
    win = SimpleNamespace(hwnd=200, title="Background Canvas App", exe="msedge.exe", cls="Chrome_WidgetWin_1", rect=(100, 50, 500, 350), pid=222)
    c_canvas = eyes_mod.Control(id=10, role="custom", name="Play", rect=(200, 150, 260, 190), value="", key=(5, 10), hwnd=200)
    changed = [False]

    class _FakeEyes:
        def __init__(self):
            self.screen = scr
        def scene(self, timeout=0.6, hwnd=0):
            ctrl = eyes_mod.Control(id=10, role="custom", name="Playing" if changed[0] else "Play", rect=(200, 150, 260, 190), value="", key=(5, 10), hwnd=200)
            return eyes_mod.Scene(win, [ctrl], False, True, 1.0)
        def invoke_control(self, c, x=-1, y=-1):
            return False  # UIA unsupported -> must fall back to Tier-2 PostMessageW!
        def set_value(self, c, text):
            return False  # UIA SetValue unsupported -> must fall back to Tier-2 PostMessageW WM_CHAR!

    monkeypatch.setitem(models.CONFIG, "SIGHTLINE_CURSOR_MODE", "dual")
    monkeypatch.setattr(runner_mod.desktop, "exists", lambda hw: hw == 200)
    monkeypatch.setattr(runner_mod.desktop, "shown", lambda hw: hw == 200)
    monkeypatch.setattr(runner_mod.desktop, "foreground", lambda: 999)
    monkeypatch.setattr(runner_mod.desktop, "activate", lambda hw, *a, **k: events["activate"].append(hw) or True)
    monkeypatch.setattr(bg_win, "is_minimized", lambda hw: False)
    monkeypatch.setattr(bg_win, "post_click", lambda hw, x, y, btn="left", cnt=1: (events["post_click"].append((hw, x, y, btn)), changed.__setitem__(0, True), True)[-1])
    monkeypatch.setattr(bg_win, "post_type", lambda hw, txt, x=None, y=None: (events["post_type"].append((hw, txt)), True)[-1])
    monkeypatch.setattr(bg_win, "post_scroll", lambda hw, x, y, dx=0, dy=0: (events["post_scroll"].append((hw, dx, dy)), True)[-1])

    h = hands_mod.Hands(watch_user=False)
    h.click = lambda *a, **k: events["phys_click"].append(a)
    r = runner_mod.Runner(_FakeEyes(), h)
    r.pinned_hwnd = 200
    r.seen = r._scene()
    r.on_needs_focus = lambda msg: events["needs_focus"].append(msg)

    res_click = r.run(script.parse("click #10"))
    assert res_click.status == "ok"
    assert events["post_click"] == [(200, 230, 170, "left")]
    assert events["phys_click"] == [] and events["activate"] == []

    res_type = r.run(script.parse('type #10 "hello"'))
    assert res_type.status == "ok" and events["post_type"] == [(200, "hello")]

    res_scroll = r.run(script.parse("scroll down"))
    assert res_scroll.status == "ok" and len(events["post_scroll"]) == 1
    assert events["phys_click"] == [] and events["activate"] == []

    # 3. Dual cursor (Strict) NEVER steals physical input even when BOTH UIA and PostMessageW fail!
    monkeypatch.setattr(bg_win, "post_click", lambda *a, **k: False)
    res_fail = r.run(script.parse("click #10"))
    assert res_fail.status == "fail" and "Needs focus to click" in res_fail.note
    assert events["phys_click"] == [] and events["activate"] == []
    assert len(events["needs_focus"]) == 1


def test_v206_silent_updater_onedir_and_fast_startup(tmp_path, monkeypatch):
    """Verify v2.0.6: zero cmd/timeout popups, installer /SILENT auto-launch, onedir packaging, and lazy startup imports."""
    import hashlib
    from sightline import updater

    # 1. check() parses both Setup and Portable assets
    payload = b"MZ-setup-bytes"
    good_sha = hashlib.sha256(payload).hexdigest()
    rel_json = {
        "tag_name": "v2.0.6",
        "html_url": "https://github.com/skyzea1/sightline/releases/tag/v2.0.6",
        "assets": [
            {"name": "Sightline-v2.0.6-Setup.exe", "size": len(payload),
             "browser_download_url": "https://github.com/skyzea1/sightline/releases/download/v2.0.6/Sightline-v2.0.6-Setup.exe"},
            {"name": "Sightline-v2.0.6-Portable.exe", "size": len(payload),
             "browser_download_url": "https://github.com/skyzea1/sightline/releases/download/v2.0.6/Sightline-v2.0.6-Portable.exe"},
            {"name": "SHA256SUMS.txt", "size": 120,
             "browser_download_url": "https://github.com/skyzea1/sightline/releases/download/v2.0.6/SHA256SUMS.txt"},
        ],
    }

    class _FakeResp:
        status_code = 200
        def __init__(self, text="", data=b"", json_data=None):
            self.text, self._data, self._json = text, data, json_data
            self.headers = {"content-length": str(len(data))} if data else {}
        def raise_for_status(self): pass
        def json(self): return self._json
        def iter_bytes(self, chunk_size=1024): yield self._data
        def __enter__(self): return self
        def __exit__(self, *a): pass

    monkeypatch.setattr(
        updater.httpx, "get",
        lambda url, **k: _FakeResp(json_data=rel_json) if "api.github.com" in url else _FakeResp(text=f"{good_sha}  Sightline-v2.0.6-Setup.exe\n"),
    )
    monkeypatch.setattr(updater.httpx, "stream", lambda *a, **k: _FakeResp(data=payload))

    info = updater.check()
    assert info.setup_name == "Sightline-v2.0.6-Setup.exe"
    assert info.exe_name == "Sightline-v2.0.6-Portable.exe"

    # 2. Installed build detection (_internal or unins000.exe)
    inst_dir = tmp_path / "Installed"
    inst_dir.mkdir()
    (inst_dir / "_internal").mkdir()
    inst_exe = inst_dir / "Sightline.exe"
    inst_exe.write_bytes(b"old")
    assert updater.is_installed_build(inst_exe) is True

    port_dir = tmp_path / "Portable"
    port_dir.mkdir()
    port_exe = port_dir / "Sightline-v2.0.5-Portable.exe"
    port_exe.write_bytes(b"old")
    assert updater.is_installed_build(port_exe) is False

    # 3. download_and_verify selects Setup installer for installed builds and reports percentage
    pcts = []
    staged_setup = updater.download_and_verify(info, inst_exe, on_pct=pcts.append)
    assert staged_setup.name.endswith("-Setup.exe")
    assert pcts and pcts[-1] == 1.0
    staged_setup.unlink(missing_ok=True)

    # 4. apply_and_restart launches /SILENT for Setup and hidden PowerShell (no cmd/timeout) for Portable
    calls = []
    monkeypatch.setattr(updater.sys, "platform", "win32")
    monkeypatch.setattr(updater.subprocess, "Popen", lambda cmd, **kw: calls.append((cmd, kw)))

    fake_setup = tmp_path / "Sightline-v2.0.6-Setup.exe"
    fake_setup.write_bytes(b"setup")
    updater.apply_and_restart(fake_setup, inst_exe)
    assert "/SILENT" in calls[-1][0] and "/CLOSEAPPLICATIONS" in calls[-1][0]

    fake_port = port_exe.with_name(port_exe.name + ".new")
    fake_port.write_bytes(b"new")
    updater.apply_and_restart(fake_port, port_exe)
    cmd_port, kw_port = calls[-1]
    assert cmd_port[0].lower() == "powershell.exe"
    assert "-EncodedCommand" in cmd_port
    assert kw_port.get("creationflags") == 0x08000000  # CREATE_NO_WINDOW only (no DETACHED_PROCESS)

    # 5. Source checks: no timeout /t in updater.py, onedir + WizardSilent in Sightline.iss, lazy imports in __main__.py
    from pathlib import Path
    upd_src = Path("sightline/updater.py").read_text(encoding="utf-8")
    assert "timeout /t" not in upd_src
    iss_src = Path("installer/Sightline.iss").read_text(encoding="utf-8")
    assert "SourceDir" in iss_src and "recursesubdirs" in iss_src and "Check: WizardSilent" in iss_src
    main_src = Path("sightline/__main__.py").read_text(encoding="utf-8")
    top_main = main_src.split("def doctor")[0]
    assert "from .eyes import" not in top_main and "from .hands import" not in top_main


def test_v207_bg_scroll_drag_open_wait_and_glow(monkeypatch):
    """Verify v2.0.7: background scroll top/bottom, RangeValuePattern slider & bg drag, open args, numeric wait, and Window Glow."""
    import time
    from types import SimpleNamespace
    from sightline import bg_win, models, runner
    from sightline.eyes import Control, Scene
    from sightline.script import parse

    # 1. split_launch_command handles CLI flags + URLs + quoted paths
    prog, args = runner.split_launch_command('chrome --guest https://www.youtube.com')
    assert prog == "chrome" and args == ["--guest", "https://www.youtube.com"]
    prog2, args2 = runner.split_launch_command('"C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe" --guest')
    assert prog2.endswith("chrome.exe") and args2 == ["--guest"]

    # 2. Fake background runner environment in Dual cursor (Strict) mode
    monkeypatch.setitem(models.CONFIG, "SIGHTLINE_CURSOR_MODE", "dual")
    monkeypatch.setitem(models.CONFIG, "SIGHTLINE_WINDOW_GLOW", "1")
    win = SimpleNamespace(hwnd=5555, title="YouTube - Google Chrome", cls="Chrome_WidgetWin_1", pid=99, exe="chrome.exe", rect=(0, 0, 1280, 800))
    slider = Control(id=64, role="slider", name="Volume", rect=(100, 700, 200, 720), key=(64,), hwnd=5555)
    scene = Scene(window=win, controls=[slider], panes=[])

    range_calls, edge_calls, drag_calls, glow_calls = [], [], [], []
    class _FakeEyes:
        def scene(self, timeout=0.6, hwnd=0): return scene
        def set_range(self, c, frac):
            range_calls.append((c.id, round(frac, 2)))
            return True
    class _FakeHands:
        sent = 0
        meddled = True   # user is actively using physical mouse/keyboard!
        taken = True
        target_hwnd = 0
        on_type = None
        def check(self): pass
        def give_way(self): raise AssertionError("Must not yield/pause in Strict dual cursor mode")
        def regain(self): raise AssertionError("Must not regain physical cursor in Strict dual cursor mode")
        def sleep(self, s): time.sleep(s)
        def drag(self, *a, **k): raise AssertionError("Must not steal real mouse for drag in Strict mode")
    class _FakeOverlay:
        def trail(self, *a, **k): pass
        def ghost(self, *a, **k): pass
        def glow(self, hwnd): glow_calls.append(hwnd)
        def ghost_done(self): glow_calls.append(0)

    monkeypatch.setattr(runner.desktop, "exists", lambda h: h == 5555)
    monkeypatch.setattr(runner.desktop, "foreground", lambda: 9999)  # DIFFERENT app in foreground!
    monkeypatch.setattr(runner.desktop, "pid_of", lambda h: 777 if h == 9999 else 99)
    monkeypatch.setattr(bg_win, "post_scroll_edge", lambda h, x, y, edge: (edge_calls.append((h, edge)) or True))
    monkeypatch.setattr(bg_win, "post_drag", lambda h, x1, y1, x2, y2, **k: (drag_calls.append((h, x1, y1, x2, y2)) or True))

    r = runner.Runner(_FakeEyes(), _FakeHands(), overlay=_FakeOverlay())
    r.pinned_hwnd = 5555
    r.seen = scene
    assert 5555 in glow_calls

    # 3. scroll top runs in background even when another window (9999) is in front
    res_top = r.run(parse("scroll top"))
    assert res_top.status == "ok" and edge_calls == [(5555, "top")]

    # 4. drag on a slider uses UIA RangeValuePattern directly in background without touching real mouse
    r.view = SimpleNamespace(to_screen=lambda x, y: (x, y))
    res_slider = r.run(parse("drag #64 -> 150,710"))
    assert res_slider.status == "ok" and range_calls == [(64, 0.5)]

    # 5. general drag uses background PostMessageW drag without stealing physical mouse
    res_drag = r.run(parse("drag 300,300 -> 500,300"))
    assert res_drag.status == "ok" and drag_calls == [(5555, 300, 300, 500, 300)]

    # 6. numeric wait actually waits the requested duration
    t0 = time.perf_counter()
    res_wait = r.run(parse("wait 150ms"))
    assert res_wait.status == "ok" and (time.perf_counter() - t0) >= 0.12

    # 7. clear_pin turns off window glow
    r.clear_pin()
    assert glow_calls[-1] == 0


def test_v208_nonetype_resilience_bg_press_shift_esc_and_occlusion(monkeypatch):
    """Verify v2.0.8: None-safe describe, background press, confirmed type readback, Shift+Esc unfocused stop, and occlusion."""
    from types import SimpleNamespace
    from sightline import agent, bg_win, hands, models, runner
    from sightline.eyes import Control, Scene
    from sightline.script import parse

    # 1. describe() survives None title/exe/control name/value (e.g. Chrome PiP window)
    pip_win = SimpleNamespace(hwnd=8888, title=None, cls="Chrome_WidgetWin_1", pid=55, exe=None, rect=(0, 0, 400, 225))
    pip_ctrl = Control(id=1, role="button", name=None, value=None, rect=(10, 10, 50, 50), key=(1,), hwnd=8888)
    monkeypatch.setattr(agent.desktop, "windows", lambda **k: [])
    txt = agent.describe(Scene(window=pip_win, controls=[pip_ctrl], panes=[]))
    assert "Window in front:" in txt

    # 2. Background press + confirmed type readback + last-target reuse in Dual cursor (Strict) mode
    monkeypatch.setitem(models.CONFIG, "SIGHTLINE_CURSOR_MODE", "dual")
    win = SimpleNamespace(hwnd=5555, title="Form Autofill Demo", cls="Chrome_WidgetWin_1", pid=99, exe="chrome.exe", rect=(0, 0, 1280, 800))
    field = Control(id=24, role="edit", name="Address Line 1:", value="", rect=(100, 200, 300, 230), key=(24,), hwnd=5555)
    after_field = Control(id=24, role="edit", name="Address Line 1:", value="742 Evergreen Terrace", rect=(100, 200, 300, 230), key=(24,), hwnd=5555)
    state = {"typed": False}
    key_calls = []

    class _FakeEyes:
        def scene(self, timeout=0.6, hwnd=0):
            return Scene(window=win, controls=[after_field if state["typed"] else field], panes=[])
        def set_value(self, c, text):
            state["typed"] = True
            return True

    class _FakeHands:
        sent = 0
        meddled = True
        taken = True
        target_hwnd = 0
        on_type = None
        def check(self): pass
        def give_way(self): raise AssertionError("Must not yield in Strict mode")
        def regain(self): raise AssertionError("Must not regain in Strict mode")
        def sleep(self, s): pass

    monkeypatch.setattr(runner.desktop, "exists", lambda h: h == 5555)
    monkeypatch.setattr(runner.desktop, "foreground", lambda: 9999)
    monkeypatch.setattr(runner.desktop, "pid_of", lambda h: 777 if h == 9999 else 99)
    monkeypatch.setattr(bg_win, "post_key", lambda h, c: (key_calls.append((h, c)) or (c in ("esc", "ctrl+a", "alt+left"))))

    r = runner.Runner(_FakeEyes(), _FakeHands())
    r.pinned_hwnd = 5555
    r.seen = Scene(window=win, controls=[field], panes=[])

    # type #24 confirms new field value in note
    res_t = r.run(parse('type #24 "742 Evergreen Terrace"'))
    assert res_t.status == "ok" and 'value is now "742 Evergreen Terrace"' in res_t.note

    # bare type "..." reuses last #24 instead of dumping into root document
    res_bare = r.run(parse('type "742 Evergreen Terrace"'))
    assert res_bare.status == "ok" and "Address Line 1:" in res_bare.note

    # press esc / ctrl+a runs in background without failing on foreground TaskSlinger
    res_p = r.run(parse("press esc"))
    assert res_p.status == "ok" and (5555, "esc") in key_calls

    # unsupported chord returns clean background_key_chord_unavailable instead of foreground error
    res_chord = r.run(parse("press ctrl+l"))
    assert res_chord.status == "fail" and "background_key_chord_unavailable" in res_chord.note

    # 3. Unfocused plain Esc does NOT stop Sightline; Shift+Esc DOES stop Sightline
    import time
    monkeypatch.setattr(hands.desktop, "foreground", lambda: 9999)
    monkeypatch.setattr(hands.desktop, "pid_of", lambda _h: 777)  # not in OWN_PIDS
    monkeypatch.setattr(hands.keys, "esc_down", lambda: True)
    monkeypatch.setattr(hands.keys, "shift_down", lambda: False)
    h = hands.Hands()
    h.arm()
    try:
        time.sleep(0.06)
        h.check()  # must NOT raise Stopped!
        monkeypatch.setattr(hands.keys, "shift_down", lambda: True)
        time.sleep(0.08)
        try:
            h.check()
            raise AssertionError("Expected Shift+Esc to raise Stopped")
        except hands.Stopped as e:
            assert "Shift+Esc" in str(e)
    finally:
        h.disarm()

    # 4. Z-order occlusion helper returns True when another window is on top
    monkeypatch.setattr(bg_win, "root_window_at", lambda x, y: 9999)
    assert bg_win.is_point_occluded(5555, 200, 200, own_pids=set()) is True
    monkeypatch.setattr(bg_win, "root_window_at", lambda x, y: 5555)
    assert bg_win.is_point_occluded(5555, 200, 200, own_pids=set()) is False


def test_v209_cache_delta_zorder_glow_chat_scroll_and_stability(monkeypatch):
    """Verify v2.0.9: 95%+ UIA delta dedup, crash.log redact_secrets, interactive card, Chromium shortcuts, taskbar focus/open, and Z-order glow."""
    from pathlib import Path
    from types import SimpleNamespace
    from sightline import cache, models, runner, watch, ground
    from sightline.eyes import Control, Scene
    from sightline.script import parse

    # 1. Smart UIA delta encoding shrinks unchanged controls for 95%+ cache hit rates
    hist = cache.ConversationHistory()
    base_lines = ['Window in front: "YouTube - Google Chrome" (chrome.exe)'] + [f'#{i} button "Item {i}"' for i in range(1, 31)]
    s1 = "\n".join(base_lines)
    assert hist.dedup_screen(s1) == s1
    hist.append_turn(s1, "click #1")
    changed_lines = list(base_lines)
    changed_lines[5] = '#5 button "Item 5 (updated)"'
    changed_lines[10] = '#10 button "Item 10 (updated)"'
    delta = hist.dedup_screen("\n".join(changed_lines))
    assert "[Screen delta" in delta and "unchanged controls omitted" in delta
    assert len(delta) < len(s1) * 0.45
    assert cache.HIGH_WATER_RATIO >= 0.85

    # 2. None-safe guards in norm(), ground.fold(), watch.alarming(), and crash logger redact_secrets
    assert runner.norm(None) == ""
    assert ground.fold(None) == ""
    assert watch.alarming(None) is False
    app_src = Path("sightline/app.py").read_text(encoding="utf-8")
    assert "secrets.redact_secrets(" in app_src and "secrets.redact_text(" not in app_src
    assert "desktop.click_through(card, False)" in app_src
    assert "<MouseWheel>" in app_src
    assert r"Working \u00b7 Shift+Esc" in app_src or "Working \u00b7 Shift+Esc" in app_src

    # 3. Non-topmost Z-order glow canvas in ink.py / overlay.py
    ink_src = Path("sightline/ink.py").read_text(encoding="utf-8")
    ov_src = Path("sightline/overlay.py").read_text(encoding="utf-8")
    assert "def place_above(" in ink_src
    assert "topmost=False" in ov_src and "place_above(" in ov_src

    # 4. Chromium ctrl+t -> UIA New Tab invoke; pinned close sets self.missed
    monkeypatch.setitem(models.CONFIG, "SIGHTLINE_CURSOR_MODE", "dual")
    win = SimpleNamespace(hwnd=5555, title="YouTube - Google Chrome", cls="Chrome_WidgetWin_1", pid=99, exe="chrome.exe", rect=(0, 0, 1280, 800))
    nt_btn = Control(id=7, role="button", name="New Tab", rect=(300, 10, 330, 36), key=(7,), hwnd=5555)
    invoked = []
    class _FakeEyes:
        def scene(self, timeout=0.6, hwnd=0): return Scene(window=win, controls=[nt_btn], panes=[])
        def invoke_control(self, c, x=-1, y=-1):
            invoked.append(c.name)
            return True
    class _FakeHands:
        sent = 0
        meddled = True
        taken = True
        target_hwnd = 0
        on_type = None
        def check(self): pass
        def give_way(self): pass
        def regain(self): pass
        def sleep(self, s): pass

    alive = {"ok": True}
    monkeypatch.setattr(runner.desktop, "exists", lambda h: alive["ok"] and h == 5555)
    monkeypatch.setattr(runner.desktop, "foreground", lambda: 9999)
    monkeypatch.setattr(runner.desktop, "pid_of", lambda h: 777 if h == 9999 else 99)

    r = runner.Runner(_FakeEyes(), _FakeHands())
    r.pinned_hwnd = 5555
    res_ct = r.run(parse("press ctrl+t"))
    assert res_ct.status == "ok" and invoked == ["New Tab"]

    alive["ok"] = False
    r._scene()
    assert r.pinned_hwnd == 0 and "pinned target window closed" in r.missed
