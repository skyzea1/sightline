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
        {"id": "accounts/fireworks/models/glm-5p4"},
    ]
    monkeypatch.setattr(models, "_rows", lambda provider, params=None: rows)
    offers = models.list_models("fireworks")
    by_id = {o.id: o for o in offers}
    assert by_id["accounts/fireworks/models/deepseek-v4p1-fast"].title == "deepseek-v4p1-fast"
    assert by_id["accounts/fireworks/models/deepseek-v4p1-fast"].vision is False
    assert by_id["accounts/fireworks/routers/deepseek-v4p1-turbo"].title == "deepseek-v4p1-turbo (router)"
    assert by_id["accounts/fireworks/routers/deepseek-v4p1-turbo"].vision is True
    assert by_id["accounts/fireworks/models/glm-5p4"].title == "glm-5p4"
