from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from jarvis.config import load_config
from jarvis.intelligence.brain import BrainResponse
from jarvis.service.runtime import JarvisRuntime
from jarvis.voice.echo import EchoGuard
from jarvis.voice.manager import VoiceManager
from jarvis.voice.trace import VoiceTurnTrace
from jarvis.voice.vad import SileroVAD, SpeechSegment, create_segmenter
from jarvis.voice.wake import WakeEvent


class FakeVAD:
    available = True

    def __init__(self, threshold: float = 0.01) -> None:
        self.threshold = threshold
        self.reset_count = 0

    def probability(self, window: np.ndarray) -> float:
        rms = float(np.sqrt(np.mean(np.square(window))) + 1e-12)
        return 1.0 if rms >= self.threshold else 0.0

    def reset(self) -> None:
        self.reset_count += 1

    def status(self):
        return {"engine": "fake", "available": True}


class FakeResult:
    text = "abre la calculadora"
    model = "fake-whisper"
    language = "es"
    error = ""
    duration = 1.0
    probability = 1.0
    latency_ms = 1
    available = True

    def to_dict(self):
        return {"text": self.text, "model": self.model, "error": self.error}


class FakeSTT:
    def __init__(self) -> None:
        self.calls = 0

    def transcribe(self, audio, **kwargs):
        self.calls += 1
        return FakeResult()

    def status(self):
        return {"loaded_models": []}


class WakeOnlySTT(FakeSTT):
    def transcribe(self, audio, **kwargs):
        self.calls += 1
        return SimpleNamespace(
            text="JARVIS",
            model="fake",
            language="es",
            error="",
            duration=0.5,
            probability=1.0,
            latency_ms=1,
            available=True,
            to_dict=lambda: {"text": "JARVIS"},
        )


class FakeTTS:
    available = True

    def __init__(self) -> None:
        self.spoken: list[str] = []

    def speak(self, text, **kwargs):
        self.spoken.append(text)
        return {"ok": True, "spoken": text, "error": "", "latency_ms": 1}

    def status(self):
        return {"engine": "fake", "available": True, "voice": "fake", "error": ""}


class FakeBrain:
    def __init__(self) -> None:
        self.texts: list[str] = []

    def respond(self, text, runtime, cancel_event=None, history_since=None):
        self.texts.append(text)
        return BrainResponse(text="Respuesta a " + text, provider="fake", model="fake")

    def status(self):
        return {"provider": "fake"}


class FakeWake:
    def check_oww(self, audio):
        return None

    def check_keyword(self, audio):
        return None

    matcher = __import__("jarvis.voice.keywords", fromlist=["ExactWakeMatcher"]).ExactWakeMatcher()


def _speech(seconds: float, amplitude: float = 0.05) -> list[np.ndarray]:
    total = int(16000 * seconds)
    samples = np.full(total, amplitude, dtype=np.float32)
    return [samples[i : i + 512] for i in range(0, len(samples), 512)]


def _silence(seconds: float) -> list[np.ndarray]:
    total = int(16000 * seconds)
    samples = np.zeros(total, dtype=np.float32)
    return [samples[i : i + 512] for i in range(0, len(samples), 512)]


def test_endpointing_waits_1200ms_and_keeps_natural_pauses():
    from pydantic import ValidationError

    from jarvis.config import VoiceConfig

    config = load_config(reload=True).model_copy(deep=True)
    config.voice.silence_ms = 1200
    config.voice.pre_roll_ms = 400
    segmenter = create_segmenter(FakeVAD(), "command", config)

    segments = []
    frames = _speech(1.5) + _silence(0.7) + _speech(0.5) + _silence(1.4)
    for frame in frames:
        segments.extend(segmenter.feed(frame))

    assert len(segments) == 1
    assert segments[0].duration >= 2.5
    assert segments[0].forced is False
    assert VoiceConfig(silence_ms=1200).silence_ms == 1200
    # FASE 1: el endpoint rápido configurable (500–700 ms) es válido.
    assert VoiceConfig(silence_ms=650).silence_ms == 650
    with pytest.raises(ValidationError):
        VoiceConfig(silence_ms=400)
    with pytest.raises(ValidationError):
        VoiceConfig(silence_ms=2500)


def test_endpointing_splits_on_real_end_of_turn():
    config = load_config(reload=True).model_copy(deep=True)
    config.voice.silence_ms = 1200
    segmenter = create_segmenter(FakeVAD(), "command", config)

    segments = []
    for frame in _speech(0.5) + _silence(1.5) + _speech(0.5) + _silence(1.4):
        segments.extend(segmenter.feed(frame))

    assert len(segments) == 2


def test_fast_endpoint_650ms_emits_one_segment():
    config = load_config(reload=True).model_copy(deep=True)
    config.voice.silence_ms = 650
    segmenter = create_segmenter(FakeVAD(), "command", config)

    segments = []
    for frame in _speech(0.5) + _silence(0.75):
        segments.extend(segmenter.feed(frame))

    assert len(segments) == 1
    assert 600 <= segments[0].endpoint_ms <= 900
    assert segments[0].duration >= 0.4


def test_speech_ms_does_not_count_pre_roll_or_silence():
    config = load_config(reload=True).model_copy(deep=True)
    config.voice.pre_roll_ms = 400
    segmenter = create_segmenter(FakeVAD(), "command", config)

    for frame in _silence(0.4) + _speech(0.2):
        segmenter.feed(frame)

    assert segmenter.in_speech is True
    # 200 ms de voz real, no 400 ms de pre-roll + 200 ms.
    assert 150 <= segmenter.speech_ms <= 260
    assert segmenter.speech_ms < 400


def test_long_utterance_is_not_force_cut_at_15_seconds():
    config = load_config(reload=True).model_copy(deep=True)
    config.voice.silence_ms = 1200
    config.voice.max_utterance_seconds = 45.0
    segmenter = create_segmenter(FakeVAD(), "command", config)

    segments = []
    for frame in _speech(20.0) + _silence(1.4):
        segments.extend(segmenter.feed(frame))

    assert len(segments) == 1
    assert segments[0].forced is False
    assert segments[0].duration >= 19.0


def test_echo_guard_rejects_playback_and_allows_user_voice():
    guard = EchoGuard(correlation_threshold=0.5, energy_ratio=1.8, min_rms=0.001)
    rng = np.random.default_rng(3)
    envelope = 0.45 + 0.35 * np.sin(np.linspace(0, 18, 16000))
    reference = (rng.normal(0, 1, 16000) * envelope).astype(np.float32) * 0.04
    for offset in range(0, len(reference), 1024):
        guard.add_reference(reference[offset : offset + 1024], 16000)
        guard.add_mic(reference[offset : offset + 1024] * 0.45, 16000)
    assert guard.is_echo() is True

    guard.reset()
    user = (rng.normal(0, 1, 16000) * 0.09).astype(np.float32)
    for offset in range(0, len(user), 1024):
        guard.add_reference(reference[offset : offset + 1024], 16000)
        guard.add_mic(user[offset : offset + 1024], 16000)
    assert guard.is_echo() is False


class _ManagerHarness:
    def __init__(self, state: str = "speaking") -> None:
        config = load_config(reload=True).model_copy(deep=True)
        config.voice.enabled = True
        config.voice.live.enabled = False
        config.voice.echo_guard = False
        config.vision.enabled = False
        config.vision.continuous = False
        self.config = config
        self.runtime = JarvisRuntime(config)
        self.manager = VoiceManager(config, self.runtime)
        self.manager.vad = FakeVAD()
        self.manager.wake = FakeWake()
        self.manager._seg_command = create_segmenter(FakeVAD(), "command", config)
        self.manager._seg_keyword = create_segmenter(FakeVAD(), "keyword", config)
        self.manager._seg_barge = create_segmenter(FakeVAD(), "command", config)
        self.manager.stt = FakeSTT()
        self.manager.tts = FakeTTS()
        self.manager.brain = FakeBrain()
        self.manager._state = state
        self.manager._tts_barge_allowed = True
        self.manager._tts_done.clear()
        self.manager._listen_deadline = time.time() + 30
        self.thread = threading.Thread(target=self.manager._controller_loop, daemon=True)
        self.thread.start()

    def feed(self, frames):
        for frame in frames:
            self.manager._on_audio(frame)
            time.sleep(0.001)

    def close(self) -> None:
        self.manager._stop.set()
        self.runtime.shutdown()


def test_barge_in_stops_tts_captures_new_turn_and_answers():
    harness = _ManagerHarness()
    try:
        # 400 ms of speech while SPEAKING: enough for the 280 ms gate.
        harness.feed(_speech(0.4))
        deadline = time.time() + 2
        while time.time() < deadline and harness.manager._state not in {"interrupted", "listening"}:
            time.sleep(0.02)
        assert harness.manager._state in {"interrupted", "listening"}

        # Let the barge-in segmenter see the end of the utterance.
        harness.feed(_silence(1.5))
        deadline = time.time() + 5
        while time.time() < deadline and not harness.manager._last_response:
            time.sleep(0.02)

        assert harness.manager._last_instruction == "abre la calculadora"
        assert "Respuesta a" in harness.manager._last_response
        assert harness.manager.tts.spoken
    finally:
        harness.close()


def test_barge_in_works_while_tts_text_contains_jarvis():
    class BlockingTTS:
        available = True

        def __init__(self):
            self.started = threading.Event()

        def speak(self, text, **kwargs):
            stop_event = kwargs.get("stop_event")
            self.started.set()
            while stop_event is not None and not stop_event.is_set():
                time.sleep(0.01)
            return {"ok": True, "spoken": text, "error": "", "latency_ms": 1}

        def status(self):
            return {"engine": "fake", "available": True, "voice": "fake", "error": ""}

    config = load_config(reload=True).model_copy(deep=True)
    config.voice.enabled = True
    config.voice.echo_guard = False
    config.voice.barge_in = True
    config.voice.barge_in_min_speech_ms = 200
    config.voice.barge_in_start_guard_ms = 0
    config.vision.enabled = False
    config.vision.continuous = False
    runtime = JarvisRuntime(config)
    manager = VoiceManager(config, runtime)
    manager.vad = FakeVAD()
    manager.wake = FakeWake()
    manager._seg_command = create_segmenter(FakeVAD(), "command", config)
    manager._seg_keyword = create_segmenter(FakeVAD(), "keyword", config)
    manager._seg_barge = create_segmenter(FakeVAD(), "command", config)
    manager.stt = FakeSTT()
    manager.brain = FakeBrain()
    manager.tts = BlockingTTS()
    thread = threading.Thread(target=manager._controller_loop, daemon=True)
    try:
        thread.start()
        manager._start_tts(
            "Soy JARVIS, señor. Esta respuesta menciona mi nombre.",
            barge_in=True,
            generation=manager._generation,
        )
        assert manager.tts.started.wait(timeout=1.0)
        for frame in _speech(0.4):
            manager._on_audio(frame)
            time.sleep(0.001)
        deadline = time.time() + 2
        while time.time() < deadline and manager._state not in {"interrupted", "listening"}:
            time.sleep(0.02)
        assert manager._state in {"interrupted", "listening"}
        assert manager._last_barge_at > 0
    finally:
        manager._stop.set()
        runtime.shutdown()


def test_stale_generation_never_starts_tts():
    config = load_config(reload=True).model_copy(deep=True)
    config.voice.enabled = True
    config.vision.enabled = False
    config.vision.continuous = False
    runtime = JarvisRuntime(config)
    manager = VoiceManager(config, runtime)
    try:
        manager.tts = FakeTTS()
        manager._generation = 7
        manager._start_tts("respuesta vieja", generation=6)
        assert manager._state != "speaking"
        assert manager.tts.spoken == []
        manager._state = "processing"
        manager._generation = 9
        result = manager.stop_speaking()
        assert result["state"] == "idle"
        assert manager._generation == 10
    finally:
        runtime.shutdown()


class FakeEcho:
    def add_mic(self, frame):
        return None

    def is_echo(self):
        return True

    def reset(self):
        return None

    def status(self):
        return {"enabled": True, "last_correlation": 1.0}


def test_barge_in_ignores_echo_and_keeps_speaking():
    harness = _ManagerHarness()
    try:
        harness.manager.config.voice.echo_guard = True
        harness.manager._echo = FakeEcho()
        harness.feed(_speech(0.6))
        time.sleep(0.3)
        assert harness.manager._state == "speaking"
    finally:
        harness.close()


def test_wake_word_only_keeps_listening_without_calling_brain():
    for state in ("speaking", "listening"):
        harness = _ManagerHarness(state=state)
        try:
            harness.manager.stt = WakeOnlySTT()
            harness.manager.brain = FakeBrain()
            harness.feed(_speech(0.4))
            harness.feed(_silence(1.5))
            deadline = time.time() + 4
            while time.time() < deadline and harness.manager._state != "listening":
                time.sleep(0.02)
            assert harness.manager._state == "listening", state
            assert harness.manager.brain.texts == [], state
            assert harness.manager.tts.spoken == [], state
        finally:
            harness.close()


def test_instant_listen_skips_blocking_wake_prompt():
    harness = _ManagerHarness(state="idle")
    try:
        harness.manager.config.voice.instant_listen = True
        harness.manager._begin_listening(
            WakeEvent(source="vosk_kws", score=0.0, transcript="jarvis")
        )
        assert harness.manager._state == "listening"
        assert harness.manager.tts.spoken == []
    finally:
        harness.close()


def test_barge_allowed_even_when_response_mentions_jarvis():
    harness = _ManagerHarness()
    try:
        harness.manager._start_tts(
            "Soy JARVIS, señor. Estoy aquí.",
            barge_in=True,
            generation=harness.manager._generation,
        )
        assert harness.manager._tts_barge_allowed is True
    finally:
        harness.close()


def test_drain_audio_before_preserves_recent_onset():
    config = load_config(reload=True).model_copy(deep=True)
    config.voice.enabled = False
    config.vision.enabled = False
    config.vision.continuous = False
    runtime = JarvisRuntime(config)
    manager = VoiceManager(config, runtime)
    try:
        now = time.time()
        old = np.zeros(512, dtype=np.float32)
        recent = np.full(512, 0.05, dtype=np.float32)
        manager._queue.put((now - 2.0, old))
        manager._queue.put((now, recent))
        manager._drain_audio_before(now - 0.35)
        items = []
        while True:
            try:
                items.append(manager._queue.get_nowait())
            except Exception:
                break
        assert len(items) == 1
        assert float(np.mean(items[0][1])) > 0.04

        # Fallback: si la cola se vació, el ring conserva el audio reciente.
        manager._drain_audio()
        manager._audio_ring.clear()
        manager._audio_ring.append((now, recent))
        manager._drain_audio_before(now - 0.35)
        item = manager._queue.get_nowait()
        assert float(np.mean(item[1])) > 0.04
    finally:
        runtime.shutdown()


def test_finish_speaking_uses_recent_cutoff_not_full_drain(monkeypatch):
    config = load_config(reload=True).model_copy(deep=True)
    config.voice.enabled = False
    config.voice.follow_up_seconds = 8.0
    config.vision.enabled = False
    config.vision.continuous = False
    runtime = JarvisRuntime(config)
    manager = VoiceManager(config, runtime)
    calls: list[float] = []
    try:
        manager._state = "speaking"
        monkeypatch.setattr(
            manager,
            "_drain_audio_before",
            lambda cutoff: calls.append(cutoff),
        )
        monkeypatch.setattr(
            manager,
            "_drain_audio",
            lambda: (_ for _ in ()).throw(AssertionError("no debe vaciar todo")),
        )
        manager._finish_speaking()
        assert calls
        assert manager._state == "follow_up"
    finally:
        runtime.shutdown()


def test_trace_event_contains_llm_and_tts_metrics():
    class TimedBrain:
        def respond(self, text, runtime, cancel_event=None, history_since=None):
            return BrainResponse(
                text="Respuesta a " + text,
                provider="fake",
                model="fake",
                latency_ms=12,
                first_token_ms=7,
                streaming=True,
            )

        def status(self):
            return {"provider": "fake"}

    class TimedTTS(FakeTTS):
        def speak(self, text, **kwargs):
            self.spoken.append(text)
            return {
                "ok": True,
                "spoken": text,
                "error": "",
                "latency_ms": 120,
                "first_synth_ms": 10,
                "first_audio_ms": 20,
                "synth_total_ms": 10,
                "playback_ms": 100,
            }

    config = load_config(reload=True).model_copy(deep=True)
    config.voice.enabled = False
    config.vision.enabled = False
    config.vision.continuous = False
    runtime = JarvisRuntime(config)
    manager = VoiceManager(config, runtime)
    manager.brain = TimedBrain()
    manager.tts = TimedTTS()
    trace = VoiceTurnTrace(conversation_id="conv_test")
    try:
        manager._submit_text("hola", trace=trace)
        deadline = time.time() + 4
        payload = None
        while time.time() < deadline:
            for event in runtime.bus.journal(50):
                if event.get("type") == "voice.trace":
                    payload = event.get("data")
                    break
            if payload:
                break
            time.sleep(0.02)
        assert payload is not None
        assert payload["turn_id"] == trace.turn_id
        assert payload["llm_provider"] == "fake"
        assert payload["llm_total_ms"] == 12
        assert payload["llm_ttft_ms"] == 7
        assert payload["tts_first_audio_ms"] == 20
        assert payload["playback_ms"] == 100
    finally:
        runtime.shutdown()


def test_voice_turn_is_sent_to_brain_asynchronously():
    class FakeMemory:
        def __init__(self):
            self.calls = []

        def ingest_conversation(self, user_text, assistant_text, **kwargs):
            self.calls.append((user_text, assistant_text, kwargs))
            return {"ok": True}

    harness = _ManagerHarness(state="idle")
    memory = FakeMemory()
    harness.runtime.brain = memory
    try:
        harness.manager._submit_text("recuerda esto", trace=VoiceTurnTrace(conversation_id="conv"))
        deadline = time.time() + 4
        while time.time() < deadline and not memory.calls:
            time.sleep(0.02)
        assert memory.calls
        user_text, assistant_text, kwargs = memory.calls[0]
        assert user_text == "recuerda esto"
        assert "Respuesta a" in assistant_text
        assert kwargs["project"] == "JARVIS"
    finally:
        harness.close()


def test_barge_in_event_contains_detection_and_stop_metrics():
    config = load_config(reload=True).model_copy(deep=True)
    config.voice.enabled = False
    config.vision.enabled = False
    config.vision.continuous = False
    runtime = JarvisRuntime(config)
    manager = VoiceManager(config, runtime)
    try:
        manager._state = "speaking"
        manager._barge_onset_at = time.time() - 0.30
        manager._trace = VoiceTurnTrace(conversation_id="conv_test")
        manager._trigger_barge()
        event = next(
            item
            for item in runtime.bus.journal(20)
            if item.get("type") == "voice.barge_in"
        )
        data = event["data"]
        assert data["barge_detect_ms"] >= 250
        assert isinstance(data["audio_stop_ms"], int)
        assert manager._trace.interrupted is True
    finally:
        runtime.shutdown()


def test_audio_player_reports_first_written_block(monkeypatch):
    import jarvis.voice.audio as audio_module

    class FakeStream:
        active = True

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.active = False
            return False

        def write(self, data):
            return None

        def abort(self):
            self.active = False

    class FakeSD:
        @staticmethod
        def check_output_settings(**kwargs):
            return None

        @staticmethod
        def query_devices(*args, **kwargs):
            return {"name": "fake", "default_samplerate": 16000}

        @staticmethod
        def OutputStream(**kwargs):
            return FakeStream()

    monkeypatch.setattr(audio_module, "sd", FakeSD)
    config = load_config(reload=True).model_copy(deep=True)
    config.voice.output_device = None
    player = audio_module.AudioPlayer(config)
    calls: list[int] = []
    ok = player.play_pcm(
        np.zeros(4096, dtype=np.float32),
        16000,
        on_first_audio=lambda: calls.append(1),
    )
    assert ok is True
    assert calls == [1]


def test_stop_speaking_does_not_join_tts_in_controller_path():
    config = load_config(reload=True).model_copy(deep=True)
    config.voice.enabled = False
    config.vision.enabled = False
    config.vision.continuous = False
    runtime = JarvisRuntime(config)
    manager = VoiceManager(config, runtime)
    release = threading.Event()
    worker = threading.Thread(target=release.wait, daemon=True)
    worker.start()
    manager._tts_thread = worker
    try:
        started = time.perf_counter()
        manager._stop_speaking(cancel_generation=True, keep_barge=True)
        elapsed = time.perf_counter() - started
        assert elapsed < 0.25
        assert worker.is_alive() is True
    finally:
        release.set()
        worker.join(timeout=1)
        runtime.shutdown()


def test_audio_player_stop_does_not_wait_for_playback(monkeypatch):
    import jarvis.voice.audio as audio_module

    class FakeStream:
        def __init__(self, **kwargs):
            self.active = True
            self.aborted = False

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.active = False
            return False

        def write(self, data):
            if not self.active:
                raise RuntimeError("aborted")
            time.sleep(0.02)

        def abort(self):
            self.aborted = True
            self.active = False

    class FakeSD:
        @staticmethod
        def check_output_settings(**kwargs):
            return None

        @staticmethod
        def query_devices(*args, **kwargs):
            return {"name": "fake", "default_samplerate": 16000}

        @staticmethod
        def OutputStream(**kwargs):
            return FakeStream(**kwargs)

    monkeypatch.setattr(audio_module, "sd", FakeSD)
    config = load_config(reload=True).model_copy(deep=True)
    config.voice.output_device = None
    player = audio_module.AudioPlayer(config)
    pcm = np.zeros(48000, dtype=np.float32)
    thread = threading.Thread(target=player.play_pcm, args=(pcm, 16000), daemon=True)
    thread.start()
    time.sleep(0.1)
    started = time.perf_counter()
    player.stop()
    elapsed = time.perf_counter() - started
    assert elapsed < 0.25
    thread.join(timeout=2.0)
    assert not thread.is_alive()


def test_maintenance_unloads_idle_vlm():
    config = load_config(reload=True).model_copy(deep=True)
    config.voice.enabled = False
    config.vision.enabled = False
    config.vision.continuous = False
    runtime = JarvisRuntime(config)
    try:
        class IdleVLM:
            busy = False
            local_unloaded = False

            def idle_seconds(self):
                return 999.0

            def unload_local(self):
                self.local_unloaded = True
                return {"ok": True}

        fake = IdleVLM()
        runtime.vlm = fake
        result = runtime.run_maintenance(force=True)
        assert "lmstudio" in result["cleaned"]
        assert fake.local_unloaded is True
    finally:
        runtime.shutdown()


@pytest.fixture(scope="module")
def piper_speech():
    import io
    import wave

    from scipy.signal import resample_poly

    from jarvis.voice.tts import PiperTTS

    config = load_config(reload=True)
    tts = PiperTTS(config)
    if not tts.available:
        pytest.skip("Piper no disponible")

    def convert(text: str) -> np.ndarray:
        result = tts.synthesize(text)
        with wave.open(io.BytesIO(result.wav_bytes), "rb") as wf:
            rate = wf.getframerate()
            raw = wf.readframes(wf.getnframes())
        audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        if rate != 16000:
            audio = resample_poly(audio, 16000, rate).astype(np.float32)
        # Trim the synthesized trailing silence so the test measures the
        # intended 700 ms pause, not Piper's own 300-400 ms tail.
        audible = np.flatnonzero(np.abs(audio) > 0.01)
        if len(audible):
            audio = audio[: min(len(audio), int(audible[-1]) + 800)]
        return np.ascontiguousarray(audio)

    return convert("Jarvis, abre la calculadora."), convert("Hola, ¿cómo estás hoy?")


def test_real_vad_keeps_a_700ms_pause_inside_the_same_turn(piper_speech):
    first, second = piper_speech
    config = load_config(reload=True).model_copy(deep=True)
    config.voice.enabled = True
    config.voice.silence_ms = 1200
    config.voice.echo_guard = False
    config.vision.enabled = False
    config.vision.continuous = False
    runtime = JarvisRuntime(config)
    manager = VoiceManager(config, runtime)
    try:
        manager.vad = SileroVAD()
        if not manager.vad.available:
            pytest.skip(manager.vad.error)
        manager.wake = FakeWake()
        manager._seg_command = create_segmenter(manager.vad, "command", config)
        manager._seg_keyword = create_segmenter(manager.vad, "keyword", config)
        manager._seg_barge = create_segmenter(manager.vad, "barge", config)
        manager.stt = FakeSTT()
        manager.tts = FakeTTS()
        manager.brain = FakeBrain()
        manager._state = "listening"
        manager._listen_deadline = time.time() + 30
        thread = threading.Thread(target=manager._controller_loop, daemon=True)
        thread.start()

        gap = np.zeros(int(16000 * 0.7), dtype=np.float32)
        tail = np.zeros(int(16000 * 1.5), dtype=np.float32)
        audio = np.concatenate([first, gap, second, tail])
        for offset in range(0, len(audio), 512):
            manager._on_audio(audio[offset : offset + 512])
            time.sleep(0.001)

        deadline = time.time() + 10
        while time.time() < deadline and not manager._last_response:
            time.sleep(0.05)
        assert manager.stt.calls == 1
        assert manager._last_instruction
        assert manager._last_response
    finally:
        manager._stop.set()
        runtime.shutdown()


def test_empty_stt_keeps_listening_instead_of_going_idle():
    class EmptySTT:
        def transcribe(self, audio, **kwargs):
            return SimpleNamespace(
                text="",
                model="fake",
                language="es",
                error="",
                duration=0.1,
                probability=0.0,
                latency_ms=4,
                available=True,
            )

        def status(self):
            return {}

    harness = _ManagerHarness(state="processing")
    try:
        harness.manager.stt = EmptySTT()
        harness.manager._state = "processing"
        segment = SpeechSegment(
            audio=np.zeros(8000, dtype=np.float32),
            duration=0.5,
            started_at=time.time(),
            ended_at=time.time(),
            voiced_ms=64,
        )
        harness.manager._process_segment(
            segment,
            harness.manager._generation,
            "stt",
        )
        assert harness.manager._state == "listening"
        assert harness.manager._listen_deadline > time.time() + 3
    finally:
        harness.close()


def test_streaming_tts_speaks_sentences_incrementally():
    harness = _ManagerHarness(state="idle")
    try:
        fake = FakeTTS()
        harness.manager.tts = fake
        with harness.manager._lock:
            harness.manager._generation += 1
            generation = harness.manager._generation
        tts_queue = harness.manager._start_stream_tts(
            barge_in=False, generation=generation, trace=None
        )
        assert tts_queue is not None
        tts_queue.put("Primera frase.")
        tts_queue.put("Segunda frase.")
        tts_queue.put(None)
        assert harness.manager._tts_done.wait(3.0)
        assert fake.spoken == ["Primera frase.", "Segunda frase."]
    finally:
        harness.close()


def test_process_text_worker_streams_tts_from_deltas():
    class StreamingBrain:
        def respond(self, text, runtime, cancel_event=None, history_since=None, on_delta=None):
            if on_delta is not None:
                on_delta("Hola, señor. ")
                on_delta("Esto es una prueba en streaming.")
            return BrainResponse(
                text="Hola, señor. Esto es una prueba en streaming.",
                provider="fake",
                model="fake",
                streaming=True,
                first_token_ms=1,
            )

        def status(self):
            return {"provider": "fake"}

    harness = _ManagerHarness(state="processing")
    try:
        fake = FakeTTS()
        harness.manager.brain = StreamingBrain()
        harness.manager.tts = fake
        with harness.manager._lock:
            harness.manager._generation += 1
            generation = harness.manager._generation
        harness.manager._process_text_worker("hola", "stt", generation)
        assert harness.manager._tts_done.wait(3.0)
        assert fake.spoken == ["Hola, señor.", "Esto es una prueba en streaming."]
        assert harness.manager._last_response.startswith("Hola, señor.")
    finally:
        harness.close()
