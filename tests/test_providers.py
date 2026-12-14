from __future__ import annotations

from pathlib import Path

from jarvis import providers, secretstore


def _isolate(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(providers, "_PATH", tmp_path / "providers.json")
    monkeypatch.setattr(secretstore, "_PATH", tmp_path / "secrets.json")


def test_detects_common_keys():
    assert providers.detect("AIza" + "x" * 30)["provider"] == "gemini"
    assert providers.detect("sk-ant-" + "x" * 20)["provider"] == "anthropic"
    assert providers.detect("sk-or-v1-" + "x" * 20)["provider"] == "openrouter"
    assert providers.detect("gsk_" + "x" * 20)["provider"] == "groq"
    assert providers.detect("nvapi-" + "x" * 20)["provider"] == "nvidia"
    assert providers.detect("clave-rara")["provider"] == "custom"


def test_custom_provider_roundtrip(tmp_path: Path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    record = providers.add_provider(
        label="Mi Gemini",
        protocol="openai",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        model="gemini-2.5-flash",
        api_key="AIza-test-key-1234567890",
    )
    assert record.id.startswith("api_")
    assert providers.get_provider(record.id).label == "Mi Gemini"
    public = record.to_public()
    assert public["key_configured"] is True
    assert "AIza-test-key" not in str(public)
    assert public["key_masked"].endswith("7890")
    assert providers.set_enabled(record.id, False) is True
    assert providers.list_providers(enabled=True) == []
    assert providers.delete_provider(record.id) is True
    assert providers.get_provider(record.id) is None


def test_custom_provider_in_gateway_config(tmp_path: Path, monkeypatch):
    from jarvis.config import load_config
    from jarvis.intelligence.gateway import providers_from_config

    _isolate(tmp_path, monkeypatch)
    record = providers.add_provider(
        label="Custom",
        protocol="openai",
        base_url="https://example.invalid/v1",
        model="custom-model",
        api_key="sk-test-1234567890",
    )
    config = load_config(reload=True)
    specs = providers_from_config(config)
    spec = next(item for item in specs if item.id == record.id)
    assert spec.model == "custom-model"
    assert spec.api_key == "sk-test-1234567890"
