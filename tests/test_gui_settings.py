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
