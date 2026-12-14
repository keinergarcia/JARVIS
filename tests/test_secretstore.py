from __future__ import annotations

from pathlib import Path

from jarvis import secretstore


def test_secretstore_roundtrip_and_mask(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(secretstore, "_PATH", tmp_path / "secrets.json")
    secretstore.set_secret("gemini_api_key", "AIza1234567890")
    assert secretstore.get("gemini_api_key") == "AIza1234567890"
    assert secretstore.has("gemini_api_key") is True
    masked = secretstore.masked("gemini_api_key")
    assert "1234567890" not in masked
    assert masked.endswith("7890")
    assert secretstore.delete("gemini_api_key") is True
    assert secretstore.has("gemini_api_key") is False
