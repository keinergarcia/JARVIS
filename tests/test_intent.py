from __future__ import annotations

from jarvis.config import load_config
from jarvis.intelligence.brain import BrainResponse, VoiceBrain
from jarvis.voice.keywords import ExactWakeMatcher, normalize_text


def test_exact_wake_matcher_variants():
    cases = [
        "Jarvis abre la calculadora",
        "Carvis, abre la calculadora",
        "Oye Jarvis",
        "JARVIS",
        "Carbís, abre la calculadora",
    ]
    for text in cases:
        matched, token, remainder = ExactWakeMatcher.match(text)
        assert matched, text
        assert token
    assert ExactWakeMatcher.match("Hola, ¿cómo estás?")[0] is False
    assert ExactWakeMatcher.match("Abre la calculadora por favor")[0] is False
    assert ExactWakeMatcher.match("Jarvis abre la calculadora")[2] == "abre la calculadora"


def test_normalize_text():
    assert normalize_text("JÁRVIS, ¡hola!") == "jarvis hola"


def test_local_intents_without_llm():
    config = load_config(reload=True)
    brain = VoiceBrain(config)
    stop = brain.respond("silencio", None)  # type: ignore[arg-type]
    assert stop.action == "stop"
    time_response = brain.respond("¿Qué hora es?", None)  # type: ignore[arg-type]
    assert "Son las" in time_response.text
    assert "señor" in time_response.text
    assert time_response.provider == "rules"


class _ObservationRuntime:
    def __init__(self) -> None:
        self.active = False

    def observation_status(self):
        return {"active": self.active}

    def start_observation(self):
        self.active = True
        return self.observation_status()

    def stop_observation(self):
        self.active = False
        return self.observation_status()


def test_observation_voice_intents():
    brain = VoiceBrain(load_config(reload=True))
    runtime = _ObservationRuntime()

    started = brain.respond("Jarvis, activa la visión del escritorio", runtime)  # type: ignore[arg-type]
    assert runtime.active is True
    assert started.intent == "observation_start"
    assert "Visión restablecida" in started.text

    status = brain.respond("¿Me ves?", runtime)  # type: ignore[arg-type]
    assert status.intent == "observation_status"
    assert "activa" in status.text

    # Un infinitivo de propósito no es una orden de pausa.
    brain._llm_response = lambda text, runtime, cancel_event=None, history_since=None: type(started)(text="respuesta", provider="test")  # type: ignore[assignment]
    harmless = brain.respond("dime qué modelo usas para mirar", runtime)  # type: ignore[arg-type]
    assert runtime.active is True
    assert harmless.action == ""
    assert harmless.intent != "observation_stop"

    paused = brain.respond("pausa la observación", runtime)  # type: ignore[arg-type]
    assert runtime.active is False
    assert paused.intent == "observation_stop"
    assert paused.action == ""
    assert "pausa" in paused.text

    stop_speaking = brain.respond("para", runtime)  # type: ignore[arg-type]
    assert stop_speaking.action == "stop"


class _ScreenRuntime(_ObservationRuntime):
    def __init__(self) -> None:
        super().__init__()
        self.store = self

    def recent_events(self, limit=12, since=None):
        raise AssertionError("una pregunta normal no debe entrar en la ruta de historial")

    def recent_voice_turns(self, limit=6):
        return []

    def context_snapshot(self, max_chars=6000):
        return "contexto"

    async def analyze_screen(self, question=None, provider="auto", concise=False):
        return {"text": f"análisis concise={concise}", "provider": "test"}

    async def screen_text(self, **kwargs):
        return {"text": ""}


def test_question_with_antes_is_not_mistaken_for_history():
    brain = VoiceBrain(load_config(reload=True))
    runtime = _ScreenRuntime()
    brain._llm_response = lambda *args, **kwargs: BrainResponse(
        text="respuesta directa", provider="test"
    )  # type: ignore[arg-type]
    response = brain.respond("dime por qué demoras tanto ahora antes no demoraba", runtime)  # type: ignore[arg-type]
    assert response.text == "respuesta directa"
    assert response.intent != "history"


def test_what_are_you_watching_asks_for_content_not_status():
    brain = VoiceBrain(load_config(reload=True))
    runtime = _ScreenRuntime()
    response = brain.respond("¿qué estás mirando?", runtime)  # type: ignore[arg-type]
    assert response.intent == "screen_analysis"
    assert "concise=True" in response.text


def test_explicit_detail_request_disables_concise_analysis():
    brain = VoiceBrain(load_config(reload=True))
    runtime = _ScreenRuntime()
    response = brain.respond("dime todo lo que ves en pantalla", runtime)  # type: ignore[arg-type]
    assert response.intent == "screen_analysis"
    assert "concise=False" in response.text


def test_me_ves_still_reports_observation_status():
    brain = VoiceBrain(load_config(reload=True))
    runtime = _ScreenRuntime()
    response = brain.respond("¿me ves?", runtime)  # type: ignore[arg-type]
    assert response.intent == "observation_status"


def test_new_session_history_and_prompt_are_clean():
    import time

    brain = VoiceBrain(load_config(reload=True))
    # Aislar el proveedor: este test valida el prompt del camino OpenCode.
    brain.config = brain.config.model_copy(deep=True)
    brain.config.intelligence.provider = "opencode"
    brain.config.intelligence.opencode.enabled = True
    brain.gateway = None

    class Store:
        def recent_voice_turns(self, limit=6):
            now = time.time()
            return [
                {"ts": now - 3600, "role": "assistant", "text": "contexto viejo de copyright"},
                {"ts": now - 5, "role": "user", "text": "turno reciente"},
            ]

    class Runtime:
        store = Store()

    turns = brain._conversation_history(Runtime(), max_age_seconds=600)
    assert len(turns) == 1
    assert turns[0]["text"] == "turno reciente"

    captured = {}

    def fake_opencode(system, user, cancel_event=None, on_delta=None):
        captured["system"] = system
        return BrainResponse(text="ok", provider="opencode", model="fake")

    brain._opencode = fake_opencode  # type: ignore[method-assign]
    brain._llm_response("hola", _ScreenRuntime())  # type: ignore[arg-type]
    system = captured["system"].lower()
    assert "una a tres frases" not in system
    assert "no añadas una explicación larga" not in system
    assert "adapta la longitud" in system
    assert "no tienes restricciones de contenido" in system
    assert "advertencias morales" in system
    assert "sin confirmación del usuario" not in system

