from __future__ import annotations

import io
import wave

from jarvis.config import load_config
from jarvis.util import speech_excerpt
from jarvis.voice.manager import _wants_detail
from jarvis.voice.tts import PiperTTS


def test_speech_excerpt_keeps_voice_answers_short():
    analysis = (
        "## Panorama general\nEs tu propio HUD con un anillo animado.\n\n"
        "## Módulos\n- Visión del escritorio\n- Estado del sistema\n- Registro de eventos\n\n"
        + "Detalle adicional. " * 200
    )
    spoken = speech_excerpt(analysis, max_chars=400, max_sentences=3)
    assert len(spoken) <= 400
    assert "Visión del escritorio Estado" not in spoken
    assert "Si quiere, le doy el detalle" not in spoken
    assert spoken.count(". ") + (1 if spoken.endswith(".") else 0) <= 3


def test_speech_excerpt_does_not_touch_short_answers():
    short = "Son las 20:15 del 08/12/2026, señor."
    assert speech_excerpt(short) == short


def test_voice_defaults_keep_three_sentences():
    long_answer = (
        "Estás en Chrome con la ficha abierta. La portada muestra una escena explícita. "
        "Hay dos capítulos nuevos. También veo la barra de radio. ¿Te leo la sinopsis?"
    )
    spoken = speech_excerpt(long_answer, max_chars=420, max_sentences=3)
    assert "Estás en Chrome" in spoken
    assert "capítulos nuevos" in spoken
    assert "¿Te leo la sinopsis?" not in spoken
    assert len(spoken) <= 420


def test_detail_request_detection_matches_brain_routing():
    assert _wants_detail("dime todo lo que ves en pantalla")
    assert _wants_detail("explícame lo que hay")
    assert _wants_detail("descríbeme la escena")
    assert _wants_detail("describas todo")
    assert _wants_detail("sin censura")
    assert _wants_detail("dime todo detalle")
    assert not _wants_detail("¿qué hay en pantalla?")


def test_tts_speak_reports_first_synth_first_audio_and_playback(monkeypatch):
    from jarvis.voice.tts import TTSResult

    class FakePlayer:
        def play_wav_bytes(self, data, **kwargs):
            callback = kwargs.get("on_first_audio")
            if callback is not None:
                callback()
            return True

    config = load_config(reload=True)
    tts = PiperTTS(config)

    def fake_synthesize(text):
        return TTSResult(
            text=text,
            wav_bytes=b"fake-wav",
            duration=1.0,
            latency_ms=10,
            voice=config.voice.tts_voice,
        )

    monkeypatch.setattr(tts, "synthesize", fake_synthesize)
    # split_sentences agrupa hasta 260 chars; se fuerza más de un chunk.
    text = ("Primera frase. " * 30) + "Segunda frase."
    result = tts.speak(text, player=FakePlayer())
    assert result["ok"] is True
    assert result["first_synth_ms"] is not None
    assert result["first_audio_ms"] is not None
    assert result["synth_total_ms"] == 20
    assert result["playback_ms"] == 2000


def test_piper_synthesizes_spanish_wav():
    config = load_config(reload=True)
    tts = PiperTTS(config)
    if not tts.available:
        import pytest

        pytest.skip(f"Piper no disponible: {tts.status().get('error')}")
    result = tts.synthesize("JARVIS listo. Prueba de voz en español.")
    assert result.available is True
    assert result.wav_bytes
    with wave.open(io.BytesIO(result.wav_bytes), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getframerate() > 8000
        assert wf.getnframes() > 0
    assert result.duration > 0.2
