from __future__ import annotations

from jarvis.config import load_config
from jarvis.intelligence.gateway import ModelGateway, ProviderSpec, providers_from_config


def _openai_response(text: str = "hola") -> dict:
    return {
        "choices": [{"message": {"content": text}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 2},
    }


def test_gateway_fails_over_and_cools_down():
    calls: list[str] = []

    def transport(method, url, payload, headers, timeout):
        calls.append(url)
        if "bad" in url:
            raise RuntimeError("caído")
        return _openai_response("respuesta buena")

    gateway = ModelGateway(
        [
            ProviderSpec(id="bad", kind="openai", base_url="http://bad/v1", model="x", priority=1),
            ProviderSpec(id="good", kind="openai", base_url="http://good/v1", model="y", priority=2),
        ],
        transport=transport,
        path=None,
    )
    response = gateway.chat([{"role": "user", "content": "hola"}])
    assert response.ok
    assert response.provider == "good"
    assert len(calls) == 2
    health = gateway.health()
    bad = next(item for item in health["providers"] if item["id"] == "bad")
    assert bad["available"] is False


def test_gateway_filters_by_capability():
    gateway = ModelGateway(
        [
            ProviderSpec(id="text", kind="openai", base_url="http://text/v1", model="x", tags=frozenset({"chat"})),
            ProviderSpec(
                id="vision",
                kind="openai",
                base_url="http://vision/v1",
                model="vl",
                tags=frozenset({"chat", "vision"}),
            ),
        ],
        transport=lambda *args: _openai_response("visto"),
        path=None,
    )
    response = gateway.chat([{"role": "user", "content": "mira"}], require="vision")
    assert response.provider == "vision"


def test_gateway_parses_anthropic():
    def transport(method, url, payload, headers, timeout):
        assert url.endswith("/v1/messages")
        assert headers["x-api-key"] == "sk-ant-test"
        assert "system" in payload
        return {
            "content": [{"type": "text", "text": "desde claude"}],
            "usage": {"input_tokens": 7, "output_tokens": 4},
        }

    gateway = ModelGateway(
        [
            ProviderSpec(
                id="anthropic",
                kind="anthropic",
                base_url="https://api.anthropic.com",
                model="claude-sonnet-4-5",
                api_key="sk-ant-test",
            )
        ],
        transport=transport,
        path=None,
    )
    response = gateway.chat(
        [
            {"role": "system", "content": "Eres útil"},
            {"role": "user", "content": "hola"},
        ]
    )
    assert response.text == "desde claude"
    assert response.usage["completion_tokens"] == 4


def test_gateway_parses_ollama():
    def transport(method, url, payload, headers, timeout):
        assert url.endswith("/api/chat")
        return {
            "message": {"content": "desde ollama"},
            "prompt_eval_count": 5,
            "eval_count": 3,
        }

    gateway = ModelGateway(
        [ProviderSpec(id="ollama", kind="ollama", base_url="http://127.0.0.1:11434", model="qwen3")],
        transport=transport,
        path=None,
    )
    response = gateway.chat([{"role": "user", "content": "hola"}])
    assert response.text == "desde ollama"
    assert response.usage["completion_tokens"] == 3


def test_providers_from_config():
    config = load_config(reload=True)
    providers = providers_from_config(config)
    assert any(provider.id == "lmstudio" for provider in providers)


def test_gemini_provider_from_secret(monkeypatch):
    from jarvis import secretstore

    monkeypatch.setattr(secretstore, "get", lambda name: "test-key" if name == "gemini_api_key" else "")
    config = load_config(reload=True).model_copy(deep=True)
    config.intelligence.gemini.enabled = True
    config.intelligence.gemini.model = "gemini-2.5-flash"
    providers = providers_from_config(config)
    gemini = next(provider for provider in providers if provider.id == "gemini")
    assert gemini.api_key == "test-key"
    assert gemini.base_url.startswith("https://generativelanguage.googleapis.com")
