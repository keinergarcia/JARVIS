from __future__ import annotations

import io
import time
import wave

import numpy as np
import pytest
from scipy.signal import resample_poly

from jarvis.config import load_config
from jarvis.intelligence.brain import BrainResponse
from jarvis.service.runtime import JarvisRuntime
from jarvis.voice.audio import read_wav
from jarvis.voice.manager import VoiceManager
from jarvis.voice.stt import WhisperSTT
from jarvis.voice.tts import PiperTTS
from jarvis.voice.vad import SileroVAD, create_segmenter
from jarvis.voice.vosk_wake import VoskKeywordDetector
from jarvis.voice.wake import HybridWake


def _wav_to_audio(data: bytes) -> np.ndarray:
    with wave.open(io.BytesIO(data), "rb") as wf:
        rate = wf.getframerate()
        channels = wf.getnchannels()
        raw = wf.readframes(wf.getnframes())
    audio = np.frombuffer(raw, dtype=np.int16)
    if channels > 1:
        audio = audio.reshape(-1, channels)[:, 0]
    pcm = audio.astype(np.float32) / 32768.0
    if rate != 16000:
        pcm = resample_poly(pcm, 16000, rate).astype(np.float32)
    return np.ascontiguousarray(pcm)


@pytest.fixture(scope="module")
def tts_audio() -> dict[str, np.ndarray]:
    config = load_config(reload=True)
    tts = PiperTTS(config)
    if not tts.available:
        pytest.skip(f"Piper no disponible: {tts.status().get('error')}")
    result = {
        "jarvis": tts.synthesize("Jarvis."),
        "command": tts.synthesize("Jarvis, abre la calculadora."),
        "negative": tts.synthesize("Hola, ¿cómo estás hoy?"),
    }
    return {name: _wav_to_audio(item.wav_bytes) for name, item in result.items() if item.wav_bytes}


def test_vad_onnx_without_torch(tts_audio):
    import importlib.util

    assert importlib.util.find_spec("torch") is None
    vad = SileroVAD()
    if not vad.available:
        pytest.skip(vad.error)
    speech = tts_audio["command"]
    probs = [vad.probability(speech[i : i + 512]) for i in range(0, len(speech) - 511, 512)]
    assert max(probs) > 0.5
    vad.reset()
    silence = np.zeros(16000, dtype=np.float32)
    probs = [vad.probability(silence[i : i + 512]) for i in range(0, len(silence) - 511, 512)]
    assert sum(probs) / len(probs) < 0.2


def test_vosk_detects_exact_word_and_remainder(tts_audio):
    config = load_config(reload=True)
    detector = VoskKeywordDetector(config)
    if not detector.available:
        pytest.skip(detector.error)
    result = detector.detect(tts_audio["command"])
    assert result.wake is True
    # TTS pronunciation varies; Vosk must at least recover the command noun.
    assert "calculadora" in result.remainder
    assert result.latency_ms < 1500
    negative = detector.detect(tts_audio["negative"])
    assert negative.wake is False


def test_jarvis_voice_effects_are_safe():
    from jarvis.voice.effects import apply_jarvis_voice

    tone = np.sin(np.linspace(0, 2 * np.pi * 220, 16000)).astype(np.float32) * 0.2
    output = apply_jarvis_voice(tone, 16000)
    assert output.shape == tone.shape
    assert np.isfinite(output).all()
    assert float(np.max(np.abs(output))) <= 1.0


def test_command_likeness_gate():
    from jarvis.voice.manager import _looks_like_command

    assert _looks_like_command("abre la calculadora") is True
    assert _looks_like_command("¿qué hora es?") is True
    assert _looks_like_command("se arregla calculadora") is False
    assert _looks_like_command("") is False


def test_hybrid_wake_uses_vosk_without_whisper(tts_audio):
    config = load_config(reload=True)
    wake = HybridWake(config, stt=None)
    if not wake.vosk or not wake.vosk.available:
        pytest.skip("Vosk no disponible")
    event = wake.check_keyword(tts_audio["command"])
    assert event is not None
    assert event.source == "vosk_kws"
    assert "calculadora" in event.remainder
    assert wake.check_keyword(tts_audio["negative"]) is None


def test_wake_prompt_asks_then_listens(tts_audio):
    config = load_config(reload=True).model_copy(deep=True)
    config.voice.enabled = True
    config.voice.live.enabled = False
    config.voice.ask_on_wake = True
    # El saludo bloqueante es ahora opt-in; FASE 1 escucha al instante.
    config.voice.instant_listen = False
    config.voice.wake_prompt = "¿Qué necesitas?"
    config.vision.enabled = False
    config.vision.continuous = False
    runtime = JarvisRuntime(config)
    manager = VoiceManager(config, runtime)
    spoken: list[str] = []
    try:
        manager.stt = WhisperSTT(config)
        manager.vad = SileroVAD()

        class FakeWake:
            def check_oww(self, audio):
                return None

            def check_keyword(self, audio):
                from jarvis.voice.wake import WakeEvent

                return WakeEvent(source="vosk_kws", score=0.0, transcript="jarvis", remainder="")

            matcher = __import__("jarvis.voice.keywords", fromlist=["ExactWakeMatcher"]).ExactWakeMatcher()

        class FakeTTS:
            available = True

            def speak(self, text, **kwargs):
                spoken.append(text)
                return {"ok": True, "spoken": text, "error": "", "latency_ms": 1}

            def status(self):
                return {"engine": "fake", "available": True, "voice": "fake", "error": ""}

        manager.wake = FakeWake()
        manager.tts = FakeTTS()
        manager._seg_keyword = create_segmenter(manager.vad, "keyword")
        manager._seg_command = create_segmenter(manager.vad, "command")
        manager._state = "idle"
        import threading

        thread = threading.Thread(target=manager._controller_loop, daemon=True)
        thread.start()
        audio = np.concatenate([tts_audio["jarvis"], np.zeros(int(16000 * 0.9), dtype=np.float32)])
        for offset in range(0, len(audio), 512):
            manager._on_audio(audio[offset : offset + 512])
            time.sleep(0.001)
        deadline = time.time() + 8
        while time.time() < deadline and not spoken:
            time.sleep(0.1)
        assert "¿Qué necesitas?" in spoken
        deadline = time.time() + 5
        while time.time() < deadline and manager._state != "listening":
            time.sleep(0.1)
        assert manager._state == "listening"
    finally:
        manager._stop.set()
        runtime.shutdown()


def test_wake_instant_listen_does_not_speak_a_prompt(tts_audio):
    config = load_config(reload=True).model_copy(deep=True)
    config.voice.enabled = True
    config.voice.live.enabled = False
    config.voice.ask_on_wake = True
    config.voice.instant_listen = True
    config.vision.enabled = False
    config.vision.continuous = False
    runtime = JarvisRuntime(config)
    manager = VoiceManager(config, runtime)
    spoken: list[str] = []
    try:
        manager.vad = SileroVAD()
        if not manager.vad.available:
            pytest.skip(manager.vad.error)

        class FakeWake:
            def check_oww(self, audio):
                return None

            def check_keyword(self, audio):
                from jarvis.voice.wake import WakeEvent

                return WakeEvent(source="vosk_kws", score=0.0, transcript="jarvis", remainder="")

            matcher = __import__("jarvis.voice.keywords", fromlist=["ExactWakeMatcher"]).ExactWakeMatcher()

        class FakeTTS:
            available = True

            def speak(self, text, **kwargs):
                spoken.append(text)
                return {"ok": True, "spoken": text, "error": "", "latency_ms": 1}

            def status(self):
                return {"engine": "fake", "available": True, "voice": "fake", "error": ""}

        manager.wake = FakeWake()
        manager.tts = FakeTTS()
        manager._seg_keyword = create_segmenter(manager.vad, "keyword")
        manager._seg_command = create_segmenter(manager.vad, "command")
        manager._state = "idle"
        import threading

        thread = threading.Thread(target=manager._controller_loop, daemon=True)
        thread.start()
        audio = np.concatenate([tts_audio["jarvis"], np.zeros(int(16000 * 0.9), dtype=np.float32)])
        for offset in range(0, len(audio), 512):
            manager._on_audio(audio[offset : offset + 512])
            time.sleep(0.001)
        deadline = time.time() + 5
        while time.time() < deadline and manager._state != "listening":
            time.sleep(0.05)
        assert manager._state == "listening"
        assert spoken == []
        assert manager._last_wake_ts is not None
    finally:
        manager._stop.set()
        runtime.shutdown()


def test_real_pipeline_emits_complete_trace(tts_audio):
    config = load_config(reload=True).model_copy(deep=True)
    config.voice.enabled = True
    config.voice.silence_ms = 650
    config.voice.echo_guard = False
    config.vision.enabled = False
    config.vision.continuous = False
    runtime = JarvisRuntime(config)
    manager = VoiceManager(config, runtime)
    played: list[int] = []

    class FakePlayer:
        def play_wav_bytes(self, data, **kwargs):
            callback = kwargs.get("on_first_audio")
            if callback is not None:
                callback()
            played.append(len(data))
            return True

        def stop(self):
            return None

    class FakeBrain:
        def respond(self, text, runtime, cancel_event=None, history_since=None):
            return BrainResponse(
                text="Respuesta breve de prueba.",
                provider="fake",
                model="fake",
                latency_ms=5,
                first_token_ms=3,
            )

        def status(self):
            return {"provider": "fake"}

    try:
        manager.vad = SileroVAD()
        if not manager.vad.available:
            pytest.skip(manager.vad.error)
        manager.stt = WhisperSTT(config)
        manager.tts = PiperTTS(config)
        if not manager.tts.available:
            pytest.skip("Piper no disponible")
        manager.player = FakePlayer()
        manager.brain = FakeBrain()
        manager._seg_command = create_segmenter(manager.vad, "command", config)
        manager._seg_keyword = create_segmenter(manager.vad, "keyword", config)
        manager._seg_barge = create_segmenter(manager.vad, "command", config)
        manager._state = "listening"
        manager._listen_deadline = time.time() + 20
        import threading

        thread = threading.Thread(target=manager._controller_loop, daemon=True)
        thread.start()
        audio = np.concatenate(
            [tts_audio["command"], np.zeros(int(16000 * 1.0), dtype=np.float32)]
        )
        for offset in range(0, len(audio), 512):
            manager._on_audio(audio[offset : offset + 512])
            time.sleep(0.001)

        deadline = time.time() + 20
        trace = None
        while time.time() < deadline:
            trace = manager._last_trace
            if trace and trace.get("reason") == "spoken":
                break
            time.sleep(0.05)
        assert trace is not None
        assert trace["reason"] == "spoken"
        assert trace["turn_id"]
        assert trace["endpoint_ms"] is not None
        assert trace["stt_ms"] is not None and trace["stt_ms"] > 0
        assert trace["llm_total_ms"] == 5
        assert trace["tts_first_synth_ms"] is not None
        assert trace["tts_first_audio_ms"] is not None
        assert trace["playback_ms"] is not None and trace["playback_ms"] > 0
        assert played
        assert manager._last_response == "Respuesta breve de prueba."
    finally:
        manager._stop.set()
        runtime.shutdown()


def test_voice_manager_vosk_to_response_without_idle_whisper(tts_audio):
    config = load_config(reload=True).model_copy(deep=True)
    config.voice.enabled = True
    config.voice.live.enabled = False
    config.vision.enabled = False
    config.vision.continuous = False
    runtime = JarvisRuntime(config)
    manager = VoiceManager(config, runtime)
    try:
        manager.stt = WhisperSTT(config)
        manager.vad = SileroVAD()

        class FakeWake:
            def check_oww(self, audio):
                return None

            def check_keyword(self, audio):
                from jarvis.voice.wake import WakeEvent

                return WakeEvent(
                    source="vosk_kws",
                    score=0.0,
                    transcript="jarvis abre la calculadora",
                    remainder="abre la calculadora",
                )

            matcher = __import__("jarvis.voice.keywords", fromlist=["ExactWakeMatcher"]).ExactWakeMatcher()

        manager.wake = FakeWake()
        manager._seg_keyword = create_segmenter(manager.vad, "keyword")
        manager._seg_command = create_segmenter(manager.vad, "command")

        class FakeTTS:
            available = True

            def speak(self, text, **kwargs):
                return {"ok": True, "spoken": text, "error": "", "latency_ms": 1}

            def status(self):
                return {"engine": "fake", "available": True, "voice": "fake", "error": ""}

        class FakeBrain:
            def respond(self, text, runtime, cancel_event=None, history_since=None):
                return BrainResponse(text="Acción reconocida: " + text, provider="fake", model="fake")

            def status(self):
                return {"provider": "fake"}

        manager.tts = FakeTTS()
        manager.brain = FakeBrain()
        manager._state = "idle"
        import threading

        thread = threading.Thread(target=manager._controller_loop, daemon=True)
        thread.start()
        audio = np.concatenate(
            [tts_audio["command"], np.zeros(int(16000 * 1.1), dtype=np.float32)]
        )
        for offset in range(0, len(audio), 512):
            manager._on_audio(audio[offset : offset + 512])
            time.sleep(0.001)
        deadline = time.time() + 15
        while time.time() < deadline and not manager._last_response:
            time.sleep(0.1)
        assert manager._last_instruction == "abre la calculadora"
        assert "Acción reconocida" in manager._last_response
        assert manager.stt.status()["loaded_models"] == []
        state_deadline = time.time() + 5
        while time.time() < state_deadline and manager._state == "processing":
            time.sleep(0.02)
        assert manager._state in {"speaking", "follow_up", "idle"}
    finally:
        manager._stop.set()
        runtime.shutdown()
