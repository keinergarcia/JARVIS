"""Pruebas offline del modo Live (sin red ni dispositivo de audio)."""

from __future__ import annotations

import base64
import json

import numpy as np

from jarvis.config import load_config
from jarvis.service.runtime import JarvisRuntime
from jarvis.voice.live import GeminiLiveSession
from jarvis.voice.manager import VoiceManager
from jarvis.voice.wake import WakeEvent


def test_live_setup_payload_includes_server_vad_and_model_ref():
    config = load_config(reload=True).model_copy(deep=True)
    config.voice.live.enabled = True
    config.voice.live.model = "gemini-3.8-live"
    session = GeminiLiveSession(config)
    setup = session._setup_payload()["setup"]
    assert setup["model"] == "models/gemini-3.8-live"
    assert setup["generationConfig"]["responseModalities"] == ["AUDIO"]
    vad = setup["realtimeInputConfig"]["automaticActivityDetection"]
    assert vad["disabled"] is False
    assert vad["silenceDurationMs"] == config.voice.live.vad_silence_duration_ms
    assert vad["startOfSpeechSensitivity"].startswith("START_SENSITIVITY_")
    assert vad["endOfSpeechSensitivity"].startswith("END_SENSITIVITY_")


def test_live_parses_audio_chunks_and_turn_complete():
    config = load_config(reload=True).model_copy(deep=True)
    chunks: list[tuple[bytes, int]] = []
    events: list[dict] = []
    session = GeminiLiveSession(
        config,
        on_audio=lambda data, rate: chunks.append((data, rate)),
        on_event=events.append,
    )
    pcm = np.arange(320, dtype=np.int16).tobytes()
    session._handle_server_content(
        {
            "modelTurn": {
                "parts": [
                    {
                        "inlineData": {
                            "mimeType": "audio/pcm;rate=24000",
                            "data": base64.b64encode(pcm).decode(),
                        }
                    }
                ]
            }
        }
    )
    session._handle_server_content({"interrupted": True})
    session._handle_server_content({"turnComplete": True})
    assert chunks == [(pcm, 24000)]
    assert [e["type"] for e in events] == ["interrupted", "turn_complete"]
    assert session.playing is False


def test_live_configure_tools_transcription_and_tool_response():
    config = load_config(reload=True).model_copy(deep=True)
    config.voice.live.enabled = True
    events: list[dict] = []
    session = GeminiLiveSession(config, on_event=events.append)
    session.configure(
        system_instruction="Instrucción de prueba",
        tools=[{"name": "hora_y_fecha", "description": "Devuelve la hora."}],
    )
    setup = session._setup_payload()["setup"]
    assert setup["systemInstruction"]["parts"][0]["text"] == "Instrucción de prueba"
    assert setup["tools"][0]["functionDeclarations"][0]["name"] == "hora_y_fecha"
    assert "outputAudioTranscription" in setup
    assert setup["generationConfig"]["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"] == config.voice.live.voice

    session._handle_server_content({"inputTranscription": {"text": "hola "}})
    session._handle_server_content({"inputTranscription": {"text": "señor"}})
    session._handle_server_content({"outputTranscription": {"text": "Hola "}})
    session._handle_server_content({"outputTranscription": {"text": "señor."}})
    assert session._user_text == "hola señor"
    assert session._response_text == "Hola señor."
    assert [e["type"] for e in events] == [
        "input_transcription",
        "input_transcription",
        "output_transcription",
        "output_transcription",
    ]

    session.send_tool_response("call_1", "hora_y_fecha", {"result": "12:00"})
    payload = json.loads(session._ctrl_queue.get_nowait())
    item = payload["toolResponse"]["functionResponses"][0]
    assert item["id"] == "call_1" and item["name"] == "hora_y_fecha"
    assert item["response"] == {"result": "12:00"}


class _FakeAutomation:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict, str, bool]] = []

    def request(self, action, params, *, requested_by="mcp", wait=True):
        self.calls.append((action, dict(params), requested_by, wait))
        return {"ok": True}


class _FakeMouse:
    enabled = True

    def __init__(self) -> None:
        self.moves: list[tuple[int, int, bool]] = []

    def move_to(self, x, y, *, block=True, **kwargs):
        self.moves.append((x, y, block))
        return {"ok": True}


class _MissionStatus:
    value = "queued"


class _Mission:
    id = "mis_test"


class _StartedMission:
    status = _MissionStatus()


class _FakeMissionEngine:
    def __init__(self) -> None:
        self.created: list[tuple[str, str]] = []
        self.started: list[str] = []
        self.ran: list[str] = []

    def create(self, goal, *, title=""):
        self.created.append((goal, title))
        return _Mission()

    def start(self, mission_id):
        self.started.append(mission_id)
        return _StartedMission()

    def run_mission(self, mission_id, **kwargs):
        self.ran.append(mission_id)


def test_live_tools_cover_keyboard_mouse_click_and_background_missions():
    config = load_config(reload=True).model_copy(deep=True)
    config.voice.enabled = True
    config.voice.live.enabled = True
    config.vision.enabled = False
    config.vision.continuous = False
    config.privacy.allow_desktop_actions = True
    runtime = JarvisRuntime(config)
    manager = VoiceManager(config, runtime)
    names = {tool["name"] for tool in manager._live_tool_declarations()}
    for expected in (
        "analizar_pantalla", "leer_pantalla", "ventana_activa", "controlar_escritorio",
        "escribir_texto", "pulsar_teclas", "hacer_clic", "mover_raton", "desplazar",
        "lanzar_mision", "hora_y_fecha", "buscar_memoria", "recordar", "observacion_pantalla",
    ):
        assert expected in names
    fake_automation = _FakeAutomation()
    fake_mouse = _FakeMouse()
    fake_engine = _FakeMissionEngine()
    runtime.automation = fake_automation  # type: ignore[assignment]
    runtime.mouse = fake_mouse  # type: ignore[assignment]
    runtime.mission_engine = fake_engine  # type: ignore[assignment]
    try:
        assert manager._run_live_tool("escribir_texto", {"texto": "hola mundo"}).startswith("Hecho")
        assert manager._run_live_tool("pulsar_teclas", {"teclas": "ctrl+c"}).startswith("Hecho")
        assert manager._run_live_tool("hacer_clic", {"x": 100, "y": 200, "boton": "right"}).startswith("Hecho")
        assert manager._run_live_tool("desplazar", {"delta": -120}).startswith("Hecho")
        assert manager._run_live_tool("controlar_escritorio", {"orden": "escribe hola"}).startswith("Hecho")
        assert manager._run_live_tool("controlar_escritorio", {"orden": "pulsa enter"}).startswith("Hecho")
        assert manager._run_live_tool("mover_raton", {"x": 50, "y": 60}) == "Moviendo el cursor a (50, 60)."
        assert manager._run_live_tool("lanzar_mision", {"objetivo": "Investiga algo"}).startswith("Misión lanzada en segundo plano")
        pairs = [(action, params) for action, params, *_ in fake_automation.calls]
        assert ("type_text", {"text": "hola mundo"}) in pairs
        assert ("type_text", {"text": "hola"}) in pairs
        assert ("send_keys", {"keys": "ctrl+c"}) in pairs
        assert ("send_keys", {"keys": "enter"}) in pairs
        assert ("click", {"x": 100, "y": 200, "button": "right"}) in pairs
        assert ("scroll", {"delta": -120}) in pairs
        assert all(wait is False and requested_by == "voice" for _, _, requested_by, wait in fake_automation.calls)
        assert fake_mouse.moves == [(50, 60, False)]
        assert fake_engine.created == [("Investiga algo", "")]
        assert fake_engine.started == ["mis_test"]
        import time

        deadline = time.time() + 2
        while time.time() < deadline and not fake_engine.ran:
            time.sleep(0.02)
        assert fake_engine.ran == ["mis_test"]
    finally:
        manager._stop.set()
        runtime.shutdown()


def test_wake_routes_to_live_session_and_forwards_microphone():
    config = load_config(reload=True).model_copy(deep=True)
    config.voice.enabled = True
    config.voice.live.enabled = True
    config.vision.enabled = False
    config.vision.continuous = False
    runtime = JarvisRuntime(config)

    class FakeLive:
        connected = False

        def __init__(self) -> None:
            self.started = 0
            self.audio: list[np.ndarray] = []
            self.texts: list[str] = []
            self.stopped = 0

        def start(self) -> None:
            self.started += 1

        def send_audio(self, pcm: np.ndarray) -> None:
            self.audio.append(pcm)

        def send_text(self, text: str) -> None:
            self.texts.append(text)

        def stop(self) -> None:
            self.stopped += 1

        def status(self) -> dict:
            return {"connected": True}

    manager = VoiceManager(config, runtime)
    fake = FakeLive()
    manager.live = fake  # type: ignore[assignment]
    manager._live_player = None
    try:
        manager._state = "idle"
        manager._begin_listening(
            WakeEvent(
                source="vosk_kws",
                score=0.0,
                transcript="jarvis abre la calculadora",
                remainder="abre la calculadora",
            )
        )
        assert manager._state == "live"
        assert fake.started == 1
        assert fake.texts == ["abre la calculadora"]
        frame = np.zeros(512, dtype=np.float32)
        manager._live_frame(frame)
        assert len(fake.audio) == 1
        manager._end_live()
        assert manager._state == "idle"
        assert fake.stopped == 1
    finally:
        manager._stop.set()
        runtime.shutdown()
