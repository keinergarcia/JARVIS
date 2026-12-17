from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

import jarvis.voice.audio as audio_module
from jarvis.config import ensure_token, load_config, save_config
from jarvis.intelligence.brain import VoiceBrain, match_audio_input
from jarvis.service.app import create_app
from jarvis.service.runtime import JarvisRuntime
from jarvis.voice.manager import VoiceManager


class _FakeSD:
    default = SimpleNamespace(device=(1, 2))

    def __init__(self, devices: list[dict]) -> None:
        self._devices = devices
        self._apis = [
            {"name": "MME"},
            {"name": "Windows DirectSound"},
            {"name": "Windows WASAPI"},
            {"name": "Windows WDM-KS"},
        ]

    def query_hostapis(self, index=None):
        return self._apis if index is None else self._apis[index]

    def query_devices(self, device=None, kind=None):
        return self._devices


_DEVICES = [
    {"name": "Asignador de sonido Microsoft - Input", "max_input_channels": 2, "max_output_channels": 0, "hostapi": 0, "default_samplerate": 44100.0},
    {"name": "Micrófono (Realtek(R) Audio)", "max_input_channels": 2, "max_output_channels": 0, "hostapi": 0, "default_samplerate": 44100.0},
    {"name": "Micrófono (Realtek(R) Audio)", "max_input_channels": 2, "max_output_channels": 0, "hostapi": 1, "default_samplerate": 44100.0},
    {"name": "Micrófono (Realtek(R) Audio)", "max_input_channels": 2, "max_output_channels": 0, "hostapi": 2, "default_samplerate": 48000.0},
    {"name": "SteelSeries Sonar - Microphone ", "max_input_channels": 2, "max_output_channels": 0, "hostapi": 0, "default_samplerate": 44100.0},
    {"name": "SteelSeries Sonar - Microphone (SteelSeries Sonar Virtual Audio Device)", "max_input_channels": 2, "max_output_channels": 0, "hostapi": 1, "default_samplerate": 44100.0},
    {"name": "Micrófono (EMEET SmartCam S600)", "max_input_channels": 2, "max_output_channels": 0, "hostapi": 3, "default_samplerate": 48000.0},
    {"name": "Mezcla estéreo (Realtek HD Audio Stereo input)", "max_input_channels": 2, "max_output_channels": 0, "hostapi": 3, "default_samplerate": 48000.0},
    {"name": "SteelSeries Sonar - Microphone (SteelSeries_Sonar_VAD Chat Capture Wave)", "max_input_channels": 2, "max_output_channels": 0, "hostapi": 3, "default_samplerate": 48000.0},
]


def _devices_list() -> list[dict]:
    return audio_module.available_input_devices("Micrófono (Realtek(R) Audio)")


def test_available_input_devices_groups_hostapis_and_filters(monkeypatch):
    monkeypatch.setattr(audio_module, "sd", _FakeSD(_DEVICES))
    devices = _devices_list()
    names = [item["name"] for item in devices]
    assert names[0] == "Predeterminado del sistema"
    assert "Micrófono (Realtek(R) Audio)" in names
    assert "SteelSeries Sonar - Microphone (SteelSeries Sonar Virtual Audio Device)" in names
    assert "Micrófono (EMEET SmartCam S600)" in names
    assert not any("Asignador" in name or "Mezcla" in name or "Chat Capture" in name for name in names)

    realtek = next(item for item in devices if item["name"] == "Micrófono (Realtek(R) Audio)")
    assert realtek["index"] == 2
    assert realtek["hostapi"] == "Windows DirectSound"
    assert realtek["current"] is True
    assert realtek["default"] is True
    assert realtek["exclusive"] is False

    emeet = next(item for item in devices if item["name"] == "Micrófono (EMEET SmartCam S600)")
    assert emeet["exclusive"] is True
    assert "WDM-KS" in emeet["hostapi"]
    assert emeet["current"] is False


def test_available_input_devices_marks_default_when_config_is_none(monkeypatch):
    monkeypatch.setattr(audio_module, "sd", _FakeSD(_DEVICES))
    devices = audio_module.available_input_devices(None)
    assert devices[0]["current"] is True
    assert devices[0]["value"] == "default"
    realtek = next(item for item in devices if item["name"] == "Micrófono (Realtek(R) Audio)")
    assert realtek["current"] is False


def test_match_audio_input_aliases(monkeypatch):
    monkeypatch.setattr(audio_module, "sd", _FakeSD(_DEVICES))
    devices = _devices_list()
    assert match_audio_input(devices, "realtek")["name"] == "Micrófono (Realtek(R) Audio)"
    assert match_audio_input(devices, "la diadema")["name"] == "Micrófono (Realtek(R) Audio)"
    assert match_audio_input(devices, "sonar")["name"].startswith("SteelSeries Sonar - Microphone")
    assert match_audio_input(devices, "cámara")["name"] == "Micrófono (EMEET SmartCam S600)"
    assert match_audio_input(devices, "predeterminado")["value"] == "default"
    assert match_audio_input(devices, "no existe") is None


def test_voice_manager_set_input_device_hot_switches_and_rolls_back(monkeypatch):
    class FakeMic:
        def __init__(self) -> None:
            self.running = True
            self.starts = 0
            self.stops = 0
            self.fail_next = False

        def stop(self) -> None:
            self.running = False
            self.stops += 1

        def start(self) -> None:
            self.starts += 1
            if self.fail_next:
                self.fail_next = False
                raise RuntimeError("no se pudo abrir")
            self.running = True

        def status(self) -> dict:
            return {"running": self.running, "name": "Fake Mic", "device": 99, "samplerate": 16000}

    config = load_config(reload=True).model_copy(deep=True)
    config.voice.enabled = False
    config.vision.enabled = False
    config.vision.continuous = False
    runtime = JarvisRuntime(config)
    manager = VoiceManager(config, runtime)
    fake_mic = FakeMic()
    manager.mic = fake_mic
    monkeypatch.setattr(
        "jarvis.voice.manager.describe_input_device",
        lambda value: {"index": 99, "name": "Fake Mic", "samplerate": 16000, "hostapi": "Windows DirectSound"},
    )
    monkeypatch.setattr(
        "jarvis.voice.manager.available_input_devices",
        lambda current: [{"name": "Fake Mic", "value": "Fake Mic", "current": current == "Fake Mic"}],
    )
    try:
        result = manager.set_input_device("Fake Mic")
        assert result["ok"] is True
        assert result["input_device"] == "Fake Mic"
        assert config.voice.input_device == "Fake Mic"
        assert fake_mic.starts == 1 and fake_mic.stops == 1

        fake_mic.fail_next = True
        failed = manager.set_input_device("Otro Mic")
        assert failed["ok"] is False
        assert config.voice.input_device == "Fake Mic"
        assert fake_mic.running is True
    finally:
        runtime.shutdown()


def _voice_app(tmp_path: Path, monkeypatch):
    config = load_config(reload=True).model_copy(deep=True)
    config.vision.enabled = False
    config.vision.continuous = False
    config.voice.enabled = False
    config.dashboard.enabled = False
    config.brain.enabled = False
    path = tmp_path / "jarvis.voice.json"
    save_config(config, path)
    monkeypatch.setenv("JARVIS_CONFIG", str(path))
    app = create_app(config)
    return app, config, path


class _FakeVoice:
    def __init__(self, config) -> None:
        self.config = config
        self.device = "Micrófono (Realtek(R) Audio)"
        self.mic = SimpleNamespace(
            status=lambda: {
                "running": True,
                "name": "Micrófono (Realtek(R) Audio)",
                "device": 2,
                "samplerate": 16000,
                "gain": 1.0,
                "error": "",
            }
        )

    def status(self):
        return {
            "enabled": True,
            "state": "idle",
            "muted": False,
            "microphone": self.mic.status(),
            "input_device": self.device,
            "last_instruction": "",
            "last_response": "",
            "error": "",
            "tts": {},
            "output": {},
            "stt": {},
            "wake": {"available": True, "vosk": {"available": True}},
            "vad": {"available": True},
            "audio_level": 0.0,
            "audio_ring": {},
            "brain": {},
            "endpointing": {},
            "barge_in": {},
            "devices": None,
            "privacy": {},
        }

    def input_devices(self):
        return [
            {"name": "Predeterminado del sistema", "value": "default", "current": self.device is None, "exclusive": False},
            {"name": "Micrófono (Realtek(R) Audio)", "value": "Micrófono (Realtek(R) Audio)", "current": self.device == "Micrófono (Realtek(R) Audio)", "exclusive": False},
            {"name": "Micrófono (EMEET SmartCam S600)", "value": "Micrófono (EMEET SmartCam S600)", "current": False, "exclusive": True},
        ]

    def set_input_device(self, value):
        if value not in (None, "", "default", "Micrófono (Realtek(R) Audio)"):
            return {"ok": False, "error": "Micrófono no disponible: dispositivo de prueba"}
        desired = None if value in (None, "", "default") else value
        self.device = desired
        self.config.voice.input_device = desired
        return {
            "ok": True,
            "input_device": desired,
            "device": {"name": "Micrófono (Realtek(R) Audio)", "index": 2, "samplerate": 16000, "hostapi": "Windows DirectSound"},
            "microphone": self.mic.status(),
            "devices": self.input_devices(),
        }

    def shutdown(self):
        pass


def test_voice_input_device_api_lists_and_persists(tmp_path, monkeypatch):
    app, config, path = _voice_app(tmp_path, monkeypatch)
    token = ensure_token()
    headers = {"X-JARVIS-Token": token}
    with TestClient(app) as client:
        runtime = app.state.runtime
        if runtime.voice is not None:
            runtime.voice.shutdown()
        runtime.voice = _FakeVoice(config)

        listed = client.get("/api/voice/input-devices", headers=headers)
        assert listed.status_code == 200
        body = listed.json()
        assert body["ok"] is True
        assert len(body["devices"]) == 3
        assert any(item["exclusive"] for item in body["devices"])

        changed = client.post(
            "/api/voice/input-device",
            headers=headers,
            json={"device": "default"},
        )
        assert changed.status_code == 200
        assert changed.json()["input_device"] is None
        saved = json.loads(path.read_text(encoding="utf-8"))
        assert saved["voice"]["input_device"] is None

        missing = client.post(
            "/api/voice/input-device",
            headers=headers,
            json={"device": "Micrófono (EMEET SmartCam S600)"},
        )
        assert missing.status_code == 400
        assert "Micrófono no disponible" in missing.json()["detail"]


def test_voice_commands_list_and_change_microphone(monkeypatch):
    config = load_config(reload=True).model_copy(deep=True)
    devices = [
        {"name": "Predeterminado del sistema", "value": "default", "current": False, "exclusive": False},
        {"name": "Micrófono (Realtek(R) Audio)", "value": "Micrófono (Realtek(R) Audio)", "current": True, "exclusive": False},
        {"name": "Micrófono (EMEET SmartCam S600)", "value": "Micrófono (EMEET SmartCam S600)", "current": False, "exclusive": True},
    ]

    class FakeVoice:
        def __init__(self) -> None:
            self.current = "Micrófono (Realtek(R) Audio)"
            self.calls: list[str] = []
            self.mic = SimpleNamespace(status=lambda: {"name": self.current})

        def input_devices(self):
            return [
                {**item, "current": item["value"] == self.current or (self.current is None and item["value"] == "default")}
                for item in devices
            ]

        def set_input_device(self, value):
            self.calls.append(value)
            self.current = None if value in (None, "", "default") else value
            return {
                "ok": True,
                "input_device": self.current,
                "device": {"name": self.current or "Micrófono (Realtek(R) Audio)"},
                "devices": self.input_devices(),
            }

    monkeypatch.setattr("jarvis.intelligence.brain.save_config", lambda cfg: None)
    voice = FakeVoice()
    runtime = SimpleNamespace(automation=None, voice=voice)
    brain = VoiceBrain(config)

    listed = brain.respond("¿Qué micrófonos hay?", runtime)
    assert listed.provider == "rules"
    assert listed.intent == "input_devices"
    assert "Realtek" in listed.text and "EMEET" in listed.text

    changed = brain.respond("cambia el micrófono a la diadema", runtime)
    assert not changed.error
    assert changed.intent == "input_device"
    assert voice.calls == ["Micrófono (Realtek(R) Audio)"]
    assert config.voice.input_device == "Micrófono (Realtek(R) Audio)"

    missing = brain.respond("cambia el micrófono a inventado", runtime)
    assert missing.intent == "input_device"
    assert missing.error == "not_found"

    status = brain.respond("¿qué micrófono usas?", runtime)
    assert status.intent == "input_device_status"
    assert "Realtek" in status.text


_OUTPUT_DEVICES = [
    {"name": "Altavoces (Realtek(R) Audio)", "max_input_channels": 0, "max_output_channels": 8, "hostapi": 0, "default_samplerate": 44100.0},
    {"name": "KG271U N3 (NVIDIA High Definiti", "max_input_channels": 0, "max_output_channels": 2, "hostapi": 0, "default_samplerate": 44100.0},
    {"name": "KG271U N3 (NVIDIA High Definition Audio)", "max_input_channels": 0, "max_output_channels": 2, "hostapi": 1, "default_samplerate": 44100.0},
    {"name": "KG271U N3 (NVIDIA High Definition Audio)", "max_input_channels": 0, "max_output_channels": 2, "hostapi": 2, "default_samplerate": 48000.0},
]


def test_output_resolution_prefers_blocking_hostapi_and_accepts_truncated_mme(monkeypatch):
    monkeypatch.setattr(audio_module, "sd", _FakeSD(_OUTPUT_DEVICES))
    # DirectSound devuelve el control sin reproducir; MME (nombre truncado) es
    # la primera opción para salidas, aunque el nombre configurado sea largo.
    assert audio_module.resolve_device("KG271U N3 (NVIDIA High Definition Audio)", "output") == 1
    assert audio_module.resolve_device("KG271U N3", "output") == 1
    assert audio_module.resolve_device("Altavoces (Realtek(R) Audio)", "output") == 0
    # La entrada sigue prefiriendo DirectSound.
    monkeypatch.setattr(audio_module, "sd", _FakeSD(_DEVICES))
    assert audio_module.resolve_device("Micrófono (Realtek(R) Audio)", "input") == 2


def test_audio_player_resolves_configured_output_to_mme(monkeypatch):
    monkeypatch.setattr(audio_module, "sd", _FakeSD(_OUTPUT_DEVICES))
    config = load_config(reload=True).model_copy(deep=True)
    config.voice.output_device = "KG271U N3 (NVIDIA High Definition Audio)"
    player = audio_module.AudioPlayer(config)
    assert player.device == 1


def test_dashboard_has_microphone_selector():
    root = Path(__file__).resolve().parents[1]
    html = (root / "dashboard" / "index.html").read_text(encoding="utf-8")
    script = (root / "dashboard" / "app.js").read_text(encoding="utf-8")
    styles = (root / "dashboard" / "styles.css").read_text(encoding="utf-8")
    assert 'id="mic-select"' in html
    assert "/api/voice/input-devices" in script
    assert "/api/voice/input-device" in script
    assert ".voice-device-row" in styles
