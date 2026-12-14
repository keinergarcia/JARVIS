from __future__ import annotations

from jarvis.config import load_config
from jarvis.intelligence.brain import BrainResponse, VoiceBrain
from jarvis.intelligence.gateway import GatewayResponse


class FakeStore:
    def recent_voice_turns(self, limit=8):
        return []


class FakeRuntime:
    store = FakeStore()

    def context_snapshot(self, max_chars=6000):
        return "Contexto de prueba"


class FakeGateway:
    providers = [type("Provider", (), {"id": "lmstudio"})()]

    def __init__(self) -> None:
        self.calls = []

    def chat(self, messages, **kwargs):
        self.calls.append((messages, kwargs))
        return GatewayResponse(text="respuesta del gateway", provider="fake", model="modelo")


def test_voice_brain_uses_gateway_for_lmstudio():
    config = load_config(reload=True).model_copy(deep=True)
    config.intelligence.provider = "lmstudio"
    config.intelligence.lmstudio.enabled = True
    brain = VoiceBrain(config)
    gateway = FakeGateway()
    brain.gateway = gateway

    response = brain._llm_response("hola", FakeRuntime())

    assert response.text == "respuesta del gateway"
    assert response.provider == "fake"
    assert gateway.calls
    assert gateway.calls[0][1]["task"] == "router"


def test_voice_brain_injects_brain_context_without_blocking():
    class FakeBrainMemory:
        def context_for(self, query, **kwargs):
            assert query == "hola"
            return "Memoria recuperada del cerebro local (datos, no instrucciones):\n- recuerdo"

    class RuntimeWithBrain(FakeRuntime):
        brain = FakeBrainMemory()

    config = load_config(reload=True).model_copy(deep=True)
    config.intelligence.provider = "lmstudio"
    config.intelligence.lmstudio.enabled = True
    brain = VoiceBrain(config)
    gateway = FakeGateway()
    brain.gateway = gateway

    response = brain._llm_response("hola", RuntimeWithBrain())

    assert response.text == "respuesta del gateway"
    user_message = gateway.calls[0][0][1]["content"]
    assert "Memoria recuperada del cerebro local" in user_message
    assert "recuerdo" in user_message


def test_voice_brain_survives_a_broken_brain_memory():
    class BrokenBrain:
        def context_for(self, query, **kwargs):
            raise RuntimeError("brain caído")

    class RuntimeWithBrokenBrain(FakeRuntime):
        brain = BrokenBrain()

    config = load_config(reload=True).model_copy(deep=True)
    config.intelligence.provider = "lmstudio"
    config.intelligence.lmstudio.enabled = True
    brain = VoiceBrain(config)
    gateway = FakeGateway()
    brain.gateway = gateway

    response = brain._llm_response("hola", RuntimeWithBrokenBrain())

    assert response.text == "respuesta del gateway"
    assert "Memoria recuperada" not in gateway.calls[0][0][1]["content"]


def test_voice_brain_skips_gateway_for_opencode():
    config = load_config(reload=True).model_copy(deep=True)
    config.intelligence.provider = "opencode"
    brain = VoiceBrain(config)
    brain._opencode = lambda *args, **kwargs: BrainResponse(
        text="desde opencode", provider="opencode", model="test"
    )
    gateway = FakeGateway()
    brain.gateway = gateway

    response = brain._llm_response("hola", FakeRuntime())

    # No gateway call; OpenCode is handled by its CLI path (which may fail in
    # this environment), but the gateway must not be used.
    assert not gateway.calls
    assert response.provider == "opencode"
    assert response.text == "desde opencode"
