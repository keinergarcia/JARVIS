from __future__ import annotations

import queue
import re
import threading
import time
from collections import deque
from typing import Any, TYPE_CHECKING

from ..config import JarvisConfig
from ..events import Event
from ..logging_setup import get_logger
from ..models import VoiceStatus
from ..util import new_id, speech_excerpt, truncate
from ..intelligence.brain import VoiceBrain
import numpy as np
from .audio import AudioPlayer, Microphone, available_input_devices, describe_input_device, list_audio_devices
from .echo import EchoGuard
from .stt import WhisperSTT
from .trace import VoiceTurnTrace
from .tts import PiperTTS
from .vad import SileroVAD, SpeechSegment, create_segmenter
from .wake import HybridWake, WakeEvent, normalize_text

if TYPE_CHECKING:
    from ..service.runtime import JarvisRuntime

log = get_logger("voice")

_COMMAND_STARTERS = {
    "abre", "abrir", "cierra", "cerrar", "que", "que", "como", "dime", "lee", "leer",
    "analiza", "busca", "pon", "activa", "desactiva", "apaga", "enciende", "enfoca",
    "cuanto", "cuanta", "cual", "muestrame", "muestra", "calcula", "escribe", "haz",
    "reproduce", "pausa", "deten", "detente", "para", "silencio", "gracias", "hola",
    "abreme", "cierrame", "sube", "baja", "silencia", "reanuda", "vuelve", "deja",
    "mira", "observa", "vigila", "inicia", "restablece",
}


def _looks_like_command(text: str) -> bool:
    from .keywords import normalize_text

    tokens = set(normalize_text(text).split())
    return bool(tokens & _COMMAND_STARTERS)


_DETAIL_REQUEST = re.compile(
    r"\b(explica|explicame|desarrolla|cuentame todo|todo lo|todo el|"
    r"lee|leeme|transcribe|texto completo|resume|resumen|paso a paso|"
    r"describ\w*|descrip\w*|detall\w*|sin censura|sin filtro|completo|entero|entera)\b"
)


def _wants_detail(text: str) -> bool:
    """¿El usuario ha pedido una respuesta larga o una lectura?"""
    return bool(_DETAIL_REQUEST.search(normalize_text(text or "")))


class VoiceManager:
    def __init__(self, config: JarvisConfig, runtime: "JarvisRuntime") -> None:
        self.config = config
        self.runtime = runtime
        self.bus = runtime.bus
        self.store = runtime.store
        self.brain = VoiceBrain(config)
        self.stt = WhisperSTT(config)
        self.tts = PiperTTS(config)
        self.player = AudioPlayer(config)
        self.mic = Microphone(config, self._on_audio)
        self.vad: SileroVAD | None = None
        self.wake: HybridWake | None = None
        self._state = "disabled" if not config.voice.enabled else "stopped"
        self._status = VoiceStatus(
            enabled=config.voice.enabled,
            wake_word=config.wake_word,
            wake_engine=(
                "vosk"
                if config.voice.exact_keyword_engine in {"vosk", "auto"}
                else "openwakeword"
            ),
            stt_model=config.voice.stt_model,
            tts_voice=config.voice.tts_voice,
        )
        self._queue: queue.Queue[Any] = queue.Queue(maxsize=400)
        self._stop = threading.Event()
        self._muted = False
        self._lock = threading.RLock()
        self._device_lock = threading.RLock()
        self._boot_thread: threading.Thread | None = None
        self._controller_thread: threading.Thread | None = None
        self._tts_thread: threading.Thread | None = None
        self._tts_stop = threading.Event()
        self._tts_done = threading.Event()
        self._tts_barge_allowed = False
        self._tts_generation: int | None = None
        self._tts_started_at = 0.0
        self._listen_after_tts = False
        self._seg_keyword = None
        self._seg_command = None
        self._seg_barge = None
        self._vad_barge: SileroVAD | None = None
        self._echo = EchoGuard(
            correlation_threshold=config.voice.echo_correlation_threshold,
            energy_ratio=config.voice.echo_energy_ratio,
        )
        self.player.echo_guard = self._echo
        self._generation = 0
        self._processing_thread: threading.Thread | None = None
        self._cancel_event = threading.Event()
        self._barge_capture_active = False
        self._barge_onset_at = 0.0
        self._interrupted_until = 0.0
        self._last_barge_at = 0.0
        self._listen_deadline = 0.0
        self._follow_deadline = 0.0
        self._manual_request = False
        self._manual_result: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=1)
        self._last_error = ""
        self._audio_level = 0.0
        self._last_wake_ts: float | None = None
        self._last_instruction = ""
        self._last_response = ""
        self._history_since = 0.0
        self._conversation_id = new_id("conv")
        self._trace: VoiceTurnTrace | None = None
        self._last_trace: dict[str, Any] | None = None
        # Ring de audio reciente: evita perder el onset del usuario cuando
        # termina el TTS y permite reconstruir el pre-roll del barge-in.
        self._audio_ring: deque[tuple[float, Any]] = deque(maxlen=160)

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        if not self.config.voice.enabled:
            self._set_state("disabled")
            return
        if self._boot_thread and self._boot_thread.is_alive():
            return
        if self.mic.running and self._controller_thread and self._controller_thread.is_alive():
            return
        self._stop.clear()
        self._boot_thread = threading.Thread(target=self._bootstrap, name="jarvis-voice-boot", daemon=True)
        self._boot_thread.start()

    def _bootstrap(self) -> None:
        self._set_state("loading")
        try:
            self.vad = SileroVAD()
            self.wake = HybridWake(self.config, self.stt)
            self._seg_keyword = create_segmenter(self.vad, "keyword", self.config)
            self._seg_command = create_segmenter(self.vad, "command", self.config)
            self._vad_barge = SileroVAD()
            self._seg_barge = create_segmenter(self._vad_barge, "barge", self.config)
            self.player.echo_guard = self._echo
            if not self.tts.available:
                log.warning("TTS no disponible: %s", self.tts.status().get("error"))
            self.mic.start()
            self._controller_thread = threading.Thread(
                target=self._controller_loop, name="jarvis-voice", daemon=True
            )
            self._controller_thread.start()
            self._set_state("idle")
            self.bus.publish(
                Event(
                    type="voice.ready",
                    summary="Micrófono, VAD ONNX y activación por voz iniciados",
                    data={
                        "wake_engine": "openwakeword+vosk",
                        "wake_available": bool(self.wake and self.wake.detector.available),
                        "vosk_available": bool(self.wake and self.wake.vosk and self.wake.vosk.available),
                        "tts": self.tts.available,
                        "mic": self.mic.status(),
                    },
                )
            )
        except Exception as exc:
            self._last_error = f"{type(exc).__name__}: {exc}"
            log.warning("voz no disponible: %s", self._last_error)
            self._set_state("unavailable")
            self.bus.publish(
                Event(
                    type="voice.error",
                    summary=f"Voz no disponible: {truncate(self._last_error, 220)}",
                    severity="error",
                )
            )

    def shutdown(self) -> None:
        self._stop.set()
        try:
            self._stop_speaking(cancel_generation=True, join=True)
        except Exception:
            pass
        try:
            self.mic.stop()
        except Exception:
            pass
        for thread in (self._controller_thread, self._boot_thread, self._tts_thread):
            if thread and thread.is_alive() and thread is not threading.current_thread():
                thread.join(timeout=2.0)
        self._set_state("stopped")

    # --------------------------------------------------------------------- audio
    def _on_audio(self, audio: Any) -> None:
        if self._stop.is_set() or self._muted:
            return
        try:
            samples = np.asarray(audio, dtype=np.float32).reshape(-1)
            rms = float(np.sqrt(np.mean(np.square(samples)) + 1e-12))
            self._audio_level = 0.7 * self._audio_level + 0.3 * min(1.0, rms * 8.0)
            frame = audio.copy()
            now = time.time()
            self._audio_ring.append((now, frame))
            self._queue.put_nowait((now, frame))
        except queue.Full:
            try:
                self._queue.get_nowait()
                self._queue.put_nowait((now, frame))
            except queue.Empty:
                pass

    def _drain_audio(self) -> None:
        try:
            while True:
                self._queue.get_nowait()
        except queue.Empty:
            pass

    def _drain_audio_before(self, cutoff: float) -> None:
        """Descarta audio anterior a ``cutoff`` y conserva el más reciente."""
        retained: list[tuple[float, Any]] = []
        try:
            while True:
                item = self._queue.get_nowait()
                ts, frame = item if isinstance(item, tuple) else (time.time(), item)
                if ts >= cutoff:
                    retained.append((ts, frame))
        except queue.Empty:
            pass
        if not retained:
            # La cola pudo vaciarse en una transición; el ring conserva el
            # audio reciente y evita perder el onset del usuario.
            retained = [
                (ts, frame)
                for ts, frame in self._audio_ring
                if ts >= cutoff
            ]
        for item in retained:
            try:
                self._queue.put_nowait(item)
            except queue.Full:
                break

    # ------------------------------------------------------------------ state
    def _set_state(self, state: str, *, error: str = "") -> None:
        with self._lock:
            self._state = state
            self._status.state = state
            if error:
                self._last_error = error
                self._status.error = error
        try:
            self.bus.publish(
                Event(
                    type="voice.state",
                    summary=f"Voz: {state}",
                    severity="info" if state not in {"unavailable"} else "warning",
                    data={"state": state, "error": error},
                )
            )
        except Exception:
            pass

    def _public_text(self, text: str) -> str:
        if not self.config.privacy.log_user_text:
            return "[texto de voz no registrado]"
        return truncate(text, 500)

    # ----------------------------------------------------------------- controller
    def _controller_loop(self) -> None:
        assert self.vad is not None
        assert self._seg_keyword is not None
        assert self._seg_command is not None
        while not self._stop.is_set():
            try:
                item = self._queue.get(timeout=0.1)
                frame = item[1] if isinstance(item, tuple) else item
            except queue.Empty:
                frame = None
            state = self._state
            try:
                if frame is not None:
                    if state == "idle":
                        self._idle_frame(frame)
                    elif state in {"listening", "follow_up", "interrupted"}:
                        segmenter = self._seg_barge if self._barge_capture_active else self._seg_command
                        if segmenter is not None:
                            for segment in segmenter.feed(frame):
                                self._handle_segment(segment)
                    elif state in {"speaking", "processing"}:
                        self._barge_frame(frame)
                    # muted and loading discard audio
                self._check_timeouts()
            except Exception as exc:
                log.warning("controlador de voz: %s", exc)
                self._last_error = f"{type(exc).__name__}: {exc}"
                self._set_state("idle", error=self._last_error)

    def _idle_frame(self, frame: Any) -> None:
        assert self.wake is not None
        assert self._seg_keyword is not None
        wake_event = self.wake.check_oww(frame)
        if wake_event:
            self._begin_listening(wake_event)
            return
        if not self.config.voice.exact_keyword_fallback:
            return
        for segment in self._seg_keyword.feed(frame):
            self._keyword_segment(segment)

    def _keyword_segment(self, segment: SpeechSegment) -> None:
        assert self.wake is not None
        event = self.wake.check_keyword(segment.audio)
        if event is None:
            return
        event.segment_ms = max(0, int((segment.ended_at - segment.started_at) * 1000))
        event.segment_ended_at = segment.ended_at
        if event.remainder and _looks_like_command(event.remainder):
            self._begin_listening(event, carry_remainder=True)
            return
        if event.remainder:
            # Vosk confirmed the wake, but its short remainder is acoustically
            # ambiguous ("se arregla calculadora"). Re-transcribe the full
            # segment with Whisper only in this case; idle remains Whisper-free.
            result = self.stt.transcribe(
                segment.audio,
                model_size=self.config.voice.stt_model,
                initial_prompt=None,
                beam_size=3,
            )
            if result.text:
                matched, _token, remainder = self.wake.matcher.match(result.text)
                if matched and remainder:
                    self._begin_listening(
                        WakeEvent(
                            source=event.source,
                            score=event.score,
                            transcript=result.text,
                            remainder=remainder,
                            latency_ms=event.latency_ms,
                            segment_ms=event.segment_ms,
                            segment_ended_at=event.segment_ended_at,
                        ),
                        carry_remainder=True,
                    )
                    return
        self._begin_listening(event, carry_remainder=False)

    def _begin_listening(self, event: WakeEvent, carry_remainder: bool = True) -> None:
        was_idle = self._state == "idle"
        if was_idle:
            # Cada activación desde reposo abre un contexto nuevo. La memoria
            # persistente no se borra; solo no se reinyecta en el prompt.
            self._history_since = time.time()
        trace = VoiceTurnTrace(
            conversation_id=self._conversation_id,
            source=event.source,
        )
        trace.mark_wake(
            event.source,
            decode_ms=event.latency_ms,
            segment_ms=event.segment_ms,
        )
        self._trace = trace
        if self._state in {"speaking", "processing"}:
            self._stop_speaking(cancel_generation=True)
        # No vaciar toda la cola: conserva el onset inmediato del usuario.
        # Solo se descarta el audio anterior al final del segmento de wake.
        wake_end = event.segment_ended_at or time.time()
        self._drain_audio_before(wake_end - 0.20)
        self._reset_barge()
        if self._seg_command:
            self._seg_command.reset(reset_vad=True)
        if self._seg_keyword:
            self._seg_keyword.reset(reset_vad=True)
        self._last_wake_ts = time.time()
        self._listen_deadline = time.time() + max(12.0, self.config.voice.max_utterance_seconds + 5.0)
        self._set_state("listening")
        self._publish_wake(event)
        if carry_remainder and event.remainder and len(event.remainder.strip()) >= 2:
            text = event.remainder.strip()
            self._last_instruction = text
            self._status.last_instruction = text
            self.store.add_voice_turn(
                "user",
                text,
                provider="faster-whisper",
                model=self.config.voice.stt_model,
                meta={
                    "source": event.source,
                    "wake_transcript": event.transcript,
                    "turn_id": trace.turn_id,
                },
                log_text=self.config.privacy.log_user_text,
            )
            self.bus.publish(
                Event(
                    type="voice.transcript",
                    summary=f"Instrucción: {self._public_text(text)}",
                    data={
                        "text": self._public_text(text),
                        "source": event.source,
                        "turn_id": trace.turn_id,
                    },
                )
            )
            self._submit_text(text, source=event.source, trace=trace)
        else:
            self.runtime.bus.publish(
                Event(
                    type="voice.listening",
                    summary="Escuchando instrucción",
                    data={"source": event.source, "turn_id": trace.turn_id},
                )
            )
            # FASE 1: escucha inmediata. El saludo solo se conserva como
            # comportamiento opt-in para no romper configuraciones antiguas.
            if (
                self.config.voice.ask_on_wake
                and not self.config.voice.instant_listen
                and self.tts.available
            ):
                self._start_tts(
                    self.config.voice.wake_prompt,
                    barge_in=True,
                    listen_after=True,
                    trace=trace,
                )

    def _publish_wake(self, event: WakeEvent) -> None:
        self.bus.publish(
            Event(
                type="voice.wake",
                summary=f"Palabra de activación detectada ({event.source})",
                data={
                    "source": event.source,
                    "score": round(event.score, 4),
                    "transcript": self._public_text(event.transcript) if event.transcript else "",
                    "latency_ms": event.latency_ms,
                    "segment_ms": event.segment_ms,
                    "turn_id": self._trace.turn_id if self._trace else "",
                },
            )
        )

    def _publish_trace(self, trace: VoiceTurnTrace | None, reason: str = "done") -> None:
        if trace is None or trace.published:
            return
        payload = trace.finish()
        payload["reason"] = reason
        trace.mark_published()
        self._last_trace = payload
        try:
            self.bus.publish(
                Event(
                    type="voice.trace",
                    summary=(
                        f"Traza de turno {trace.turn_id}: "
                        f"{payload.get('total_ms', 0)} ms"
                    ),
                    data=payload,
                )
            )
        except Exception:
            pass

    def _barge_frame(self, frame: Any) -> None:
        if self._state == "speaking" and self._tts_done.is_set():
            self._finish_speaking()
            return
        if not self.config.voice.barge_in or self._muted:
            return
        if self._state == "speaking" and not self._tts_barge_allowed:
            return
        if self._seg_barge is None:
            return
        if self._state == "speaking" and self.config.voice.echo_guard:
            self._echo.add_mic(frame)
            if self._echo.is_echo():
                # Playback is what the microphone is hearing: discard the
                # accumulated echo so it cannot become a false interruption.
                self._barge_onset_at = 0.0
                self._seg_barge.reset(reset_vad=True)
                return
            # Give the playback reference a moment to populate before
            # accepting a barge-in. This avoids triggering on the first TTS
            # syllables while the echo envelope is still empty.
            guard_s = max(0, int(self.config.voice.barge_in_start_guard_ms)) / 1000.0
            if guard_s and time.time() - self._tts_started_at < guard_s:
                self._seg_barge.reset(reset_vad=True)
                return
        for _segment in self._seg_barge.feed(frame):
            # A barge-in utterance only matters after the onset gate; if it
            # ended before that, drop it and wait for a clean new onset.
            self._seg_barge.reset(reset_vad=True)
        if not self._seg_barge.in_speech:
            self._barge_onset_at = 0.0
            return
        now = time.time()
        if not self._barge_onset_at:
            self._barge_onset_at = now
        required = max(100, self.config.voice.barge_in_min_speech_ms)
        if self._seg_barge.speech_ms >= required:
            self._trigger_barge()

    def _trigger_barge(self) -> None:
        if self._barge_capture_active:
            return
        now = time.time()
        detect_ms = (
            int((now - self._barge_onset_at) * 1000)
            if self._barge_onset_at
            else None
        )
        self._cancel_processing()
        with self._lock:
            self._generation += 1
            self._barge_capture_active = True
            self._barge_onset_at = 0.0
            self._last_barge_at = now
            # La transición a LISTENING ya no espera 220 ms: el echo guard
            # filtra el eco y el barge-in debe sentirse inmediato.
            self._interrupted_until = now + 0.05
            self._listen_deadline = now + max(
                12.0, self.config.voice.max_utterance_seconds + 5.0
            )
        self._set_state("interrupted")
        stop_started = time.perf_counter()
        self._stop_speaking(cancel_generation=False, keep_barge=True)
        stop_ms = int((time.perf_counter() - stop_started) * 1000)
        if self._trace is not None:
            self._trace.mark_barge(detect_ms=detect_ms, stop_ms=stop_ms)
        self.bus.publish(
            Event(
                type="voice.barge_in",
                summary="Interrupción detectada: el usuario ha empezado a hablar",
                data={
                    "source": "vad",
                    "audio_level": round(float(self._audio_level), 3),
                    "echo": self._echo.status(),
                    "turn_id": self._trace.turn_id if self._trace else "",
                    "barge_detect_ms": detect_ms,
                    "audio_stop_ms": stop_ms,
                },
            )
        )

    def _finish_speaking(self) -> None:
        self._tts_done.clear()
        # Conserva el audio más reciente (onset del usuario). Solo se descarta
        # el TTS antiguo, no las primeras palabras de la nueva intervención.
        self._drain_audio_before(time.time() - 0.35)
        self._reset_barge()
        if self._seg_command:
            self._seg_command.reset(reset_vad=True)
        if self._listen_after_tts:
            self._listen_after_tts = False
            self._listen_deadline = time.time() + 12.0
            self._set_state("listening")
            self.bus.publish(
                Event(
                    type="voice.listening",
                    summary="Escuchando después del saludo",
                    data={
                        "source": "wake_prompt",
                        "turn_id": self._trace.turn_id if self._trace else "",
                    },
                )
            )
        elif self.config.voice.follow_up_seconds > 0:
            self._follow_deadline = time.time() + self.config.voice.follow_up_seconds
            self._set_state("follow_up")
        else:
            self._drain_audio()
            self._set_state("idle")

    def _reset_barge(self) -> None:
        self._barge_capture_active = False
        self._barge_onset_at = 0.0
        self._echo.reset()
        if self._seg_barge is not None:
            self._seg_barge.reset(reset_vad=True)

    def _check_timeouts(self) -> None:
        now = time.time()
        if self._state == "interrupted" and now > self._interrupted_until:
            self._set_state("listening")
            self.bus.publish(
                Event(
                    type="voice.listening",
                    summary="Escuchando la interrupción",
                    data={"source": "barge_in"},
                )
            )
        elif self._state == "listening" and now > self._listen_deadline:
            self._reset_barge()
            if self._manual_request:
                self._finish_manual({"ok": False, "error": "timeout esperando voz"})
            self._set_state("idle")
            self._drain_audio()
        elif self._state == "speaking" and self._tts_done.is_set():
            self._finish_speaking()
        elif self._state == "follow_up" and now > self._follow_deadline:
            self._set_state("idle")
            self._drain_audio()

    # ------------------------------------------------------------- transcription
    def _is_current(self, generation: int) -> bool:
        with self._lock:
            return generation == self._generation and not self._stop.is_set()

    def _cancel_processing(self) -> None:
        event = self._cancel_event
        if event is not None:
            event.set()

    def _handle_segment(self, segment: SpeechSegment) -> None:
        source = "barge" if self._barge_capture_active else "stt"
        trace = self._trace
        if trace is None or trace.published:
            # En el modo legado con saludo, la traza del prompt ya se publicó;
            # el comando posterior es un turno nuevo.
            trace = VoiceTurnTrace(
                conversation_id=self._conversation_id,
                source=source,
            )
            self._trace = trace
        trace.mark_endpoint(
            endpoint_ms=segment.endpoint_ms,
            speech_ms=segment.voiced_ms or int(segment.duration * 1000),
        )
        with self._lock:
            self._generation += 1
            generation = self._generation
        cancel_event = threading.Event()
        self._cancel_event = cancel_event
        self._barge_capture_active = False
        self._barge_onset_at = 0.0
        self._echo.reset()
        if self._seg_barge is not None:
            self._seg_barge.reset(reset_vad=True)
        if self._seg_command is not None:
            self._seg_command.reset(reset_vad=True)
        self._set_state("processing")
        thread = threading.Thread(
            target=self._process_segment,
            args=(segment, generation, source, cancel_event, trace),
            name="jarvis-stt-brain",
            daemon=True,
        )
        self._processing_thread = thread
        thread.start()

    def _process_segment(
        self,
        segment: SpeechSegment,
        generation: int,
        source: str,
        cancel_event: threading.Event | None = None,
        trace: VoiceTurnTrace | None = None,
    ) -> None:
        trace = trace or self._trace
        result = self.stt.transcribe(
            segment.audio,
            model_size=self.config.voice.stt_model,
            initial_prompt=None,
            beam_size=3,
        )
        if trace is not None:
            trace.mark_stt(latency_ms=result.latency_ms, model=result.model)
        if not self._is_current(generation):
            return
        if not result.text:
            if result.error:
                self._last_error = result.error
                self.bus.publish(
                    Event(
                        type="voice.error",
                        summary=f"Transcripción falló: {truncate(result.error, 200)}",
                        severity="warning",
                    )
                )
            if trace is not None:
                trace.finish(error=result.error or "sin voz")
                self._publish_trace(trace, "stt_empty")
            if self._manual_request:
                self._finish_manual(
                    {"ok": False, "error": result.error or "no se detectó voz"}
                )
                self._set_state("idle")
                return
            # Una pausa después de «JARVIS» (o un ruido corto) no debe cerrar
            # el turno: se sigue escuchando unos segundos sin repetir la wake
            # word. Antes se volvía a idle y la instrucción se perdía.
            self._listen_deadline = time.time() + 6.0
            self._set_state("listening")
            return
        text = result.text.strip()
        if self._manual_request:
            self._last_instruction = text
            self._status.last_instruction = text
            self.store.add_voice_turn(
                "user",
                text,
                provider="faster-whisper",
                model=result.model,
                meta={
                    **result.to_dict(),
                    "source": source,
                    "turn_id": trace.turn_id if trace else "",
                },
                log_text=self.config.privacy.log_user_text,
            )
            self._finish_manual({"ok": True, "text": text, "stt": result.to_dict()})
            if trace is not None:
                self._publish_trace(trace, "manual")
            self._set_state("idle")
            return
        if self.wake is not None:
            matched, _token, remainder = self.wake.matcher.match(text)
            if matched:
                remainder = remainder.strip()
                if not remainder:
                    # «JARVIS» solo, también fuera del barge-in: no es una
                    # instrucción; no debe llegar al modelo ni al historial.
                    self._last_wake_ts = time.time()
                    self._listen_deadline = time.time() + 12.0
                    self._set_state("listening")
                    self.bus.publish(
                        Event(
                            type="voice.wake",
                            summary="Palabra de activación detectada; esperando instrucción",
                            data={"source": source},
                        )
                    )
                    return
                text = remainder
        if not self._is_current(generation):
            return
        self._last_instruction = text
        self._status.last_instruction = text
        self.store.add_voice_turn(
            "user",
            text,
            provider="faster-whisper",
            model=result.model,
            meta={
                **result.to_dict(),
                "source": source,
                "turn_id": trace.turn_id if trace else "",
            },
            log_text=self.config.privacy.log_user_text,
        )
        self.bus.publish(
            Event(
                type="voice.transcript",
                summary=f"Instrucción: {self._public_text(text)}",
                data={
                    "text": self._public_text(text),
                    "language": result.language,
                    "latency_ms": result.latency_ms,
                    "model": result.model,
                    "source": source,
                    "turn_id": trace.turn_id if trace else "",
                    "endpoint_ms": segment.endpoint_ms,
                },
            )
        )
        self._process_text_worker(text, source, generation, cancel_event, trace)

    def _submit_text(
        self,
        text: str,
        source: str = "stt",
        trace: VoiceTurnTrace | None = None,
    ) -> None:
        trace = trace or self._trace
        if trace is None:
            trace = VoiceTurnTrace(
                conversation_id=self._conversation_id,
                source=source,
            )
            self._trace = trace
        with self._lock:
            self._generation += 1
            generation = self._generation
        cancel_event = threading.Event()
        self._cancel_event = cancel_event
        self._set_state("processing")
        thread = threading.Thread(
            target=self._process_text_worker,
            args=(text, source, generation, cancel_event, trace),
            name="jarvis-brain",
            daemon=True,
        )
        self._processing_thread = thread
        thread.start()

    def _process_text_worker(
        self,
        text: str,
        source: str,
        generation: int,
        cancel_event: threading.Event | None = None,
        trace: VoiceTurnTrace | None = None,
    ) -> None:
        if not self._is_current(generation):
            return
        trace = trace or self._trace
        stream_queue: queue.Queue[str | None] | None = None
        stream_state = {
            "buffer": "",
            "chars": 0,
            "sentences": 0,
            "max_chars": 1400 if _wants_detail(text) else 420,
            "max_sentences": 8 if _wants_detail(text) else 3,
            "full": bool(self.config.voice.speak_full_responses),
        }

        def _flush_stream_sentence(sentence: str) -> None:
            nonlocal stream_queue
            sentence = (sentence or "").strip()
            if not sentence:
                return
            if stream_queue is None:
                started_queue = self._start_stream_tts(
                    barge_in=source != "manual",
                    generation=generation,
                    trace=trace,
                )
                if started_queue is None:
                    return
                stream_queue = started_queue
            if not stream_state["full"]:
                if stream_state["sentences"] >= stream_state["max_sentences"]:
                    return
                remaining = stream_state["max_chars"] - stream_state["chars"]
                if remaining <= 0:
                    return
                if len(sentence) > remaining:
                    cut = sentence[:remaining]
                    sentence = cut.rsplit(" ", 1)[0] or cut
            stream_queue.put(sentence)
            stream_state["chars"] += len(sentence)
            stream_state["sentences"] += 1

        def _on_delta(delta: str) -> None:
            stream_state["buffer"] += delta or ""
            while True:
                buffer = stream_state["buffer"]
                match = re.search(r"(?<=[.!?…])\s+|\n+", buffer)
                if match is None:
                    break
                sentence = buffer[: match.start()].strip()
                stream_state["buffer"] = buffer[match.end():]
                if sentence:
                    _flush_stream_sentence(sentence)
                if (
                    not stream_state["full"]
                    and stream_state["sentences"] >= stream_state["max_sentences"]
                ):
                    stream_state["buffer"] = ""
                    break

        try:
            response = self.brain.respond(
                text,
                self.runtime,
                cancel_event=cancel_event,
                history_since=self._history_since,
                on_delta=_on_delta,
            )
        except TypeError:
            if stream_queue is not None:
                stream_queue.put(None)
                return
            try:
                response = self.brain.respond(
                    text,
                    self.runtime,
                    cancel_event=cancel_event,
                    history_since=self._history_since,
                )
            except TypeError:
                response = self.brain.respond(text, self.runtime)
        if not self._is_current(generation):
            if stream_queue is not None:
                stream_queue.put(None)
            return
        if trace is not None:
            trace.mark_llm(
                provider=response.provider,
                model=response.model,
                total_ms=response.latency_ms,
                ttft_ms=getattr(response, "first_token_ms", 0),
                streaming=bool(getattr(response, "streaming", False)),
            )
        self._last_response = response.text
        self._status.last_response = response.text
        if response.text:
            self.store.add_voice_turn(
                "assistant",
                response.text,
                provider=response.provider,
                model=response.model,
                meta={
                    "intent": response.intent,
                    "error": response.error,
                    "turn_id": trace.turn_id if trace else "",
                    "llm_latency_ms": response.latency_ms,
                    "llm_ttft_ms": getattr(response, "first_token_ms", 0),
                },
                log_text=self.config.privacy.log_user_text,
            )
            try:
                from ..memory.extract import remember_profile_facts

                semantic = getattr(self.runtime, "semantic", None)
                if semantic is not None:
                    remember_profile_facts(semantic, text)
                    semantic.remember_episode(
                        f"Usuario: {text}\nJARVIS: {response.text}",
                        scope="user",
                        role="conversation",
                        metadata={"provider": response.provider, "model": response.model},
                        importance=0.35,
                    )
            except Exception:
                # Memory capture must never break a voice turn.
                pass
            self.bus.publish(
                Event(
                    type="voice.response",
                    summary="JARVIS respondió",
                    data={
                        "provider": response.provider,
                        "model": response.model,
                        "intent": response.intent,
                        "error": response.error,
                        "turn_id": trace.turn_id if trace else "",
                        "latency_ms": response.latency_ms,
                        "ttft_ms": getattr(response, "first_token_ms", 0),
                        "streaming": bool(getattr(response, "streaming", False)),
                    },
                )
            )
            # El cerebro aprende en segundo plano. Un fallo aquí no altera la
            # respuesta que el usuario acaba de recibir.
            try:
                brain = getattr(self.runtime, "brain", None)
                if brain is not None:
                    brain.ingest_conversation(
                        text,
                        response.text,
                        source_id=trace.turn_id if trace else "",
                        project="JARVIS",
                        metadata={
                            "provider": response.provider,
                            "model": response.model,
                            "intent": response.intent,
                            "conversation_id": self._conversation_id,
                            "source": source,
                        },
                    )
            except Exception:
                pass
        if response.action == "stop":
            if stream_queue is not None:
                stream_queue.put(None)
            self._stop_speaking(cancel_generation=True)
            if trace is not None:
                self._publish_trace(trace, "stop")
            self._set_state("idle")
            return
        if not response.text:
            if stream_queue is not None:
                stream_queue.put(None)
            if trace is not None:
                self._publish_trace(trace, "empty")
            self._set_state("idle")
            return
        if stream_queue is not None:
            # El TTS ya empezó con las primeras frases mientras el modelo seguía
            # generando. Se encola el resto y se cierra el flujo.
            if stream_state["buffer"]:
                _flush_stream_sentence(stream_state["buffer"])
                stream_state["buffer"] = ""
            stream_queue.put(None)
            return
        # Se guarda y muestra la respuesta completa. Si speak_full_responses
        # está activo, se pronuncia entera; si no, se usa un extracto breve.
        if self.config.voice.speak_full_responses:
            spoken = response.text
        else:
            spoken = speech_excerpt(
                response.text,
                max_chars=1400 if _wants_detail(text) else 420,
                max_sentences=8 if _wants_detail(text) else 3,
            )
        self._start_tts(
            spoken or response.text,
            barge_in=source != "manual",
            generation=generation,
            trace=trace,
        )

    # ----------------------------------------------------------------------- TTS
    def _start_tts(
        self,
        text: str,
        *,
        barge_in: bool = True,
        listen_after: bool = False,
        generation: int | None = None,
        trace: VoiceTurnTrace | None = None,
    ) -> None:
        if generation is not None and not self._is_current(generation):
            return
        if not self.tts.available:
            self._last_error = self.tts.status().get("error", "Piper no disponible")
            if trace is not None:
                self._publish_trace(trace, "tts_unavailable")
            self._set_state("idle", error=self._last_error)
            return
        self._stop_speaking(cancel_generation=False, keep_barge=True)
        self._drain_audio()
        self._echo.reset()
        if self._seg_barge is not None:
            self._seg_barge.reset(reset_vad=True)
        stop_event = threading.Event()
        self._tts_stop = stop_event
        self._tts_done.clear()
        # FASE 1: la voz no depende del texto. Si el usuario interrumpe,
        # debe poder hacerlo aunque JARVIS pronuncie su propio nombre.
        self._tts_barge_allowed = bool(self.config.voice.barge_in and barge_in)
        self._listen_after_tts = listen_after
        self._tts_generation = generation
        self._tts_started_at = time.time()
        self._set_state("speaking")
        self._tts_thread = threading.Thread(
            target=self._tts_worker,
            args=(text, generation, stop_event, trace),
            name="jarvis-tts",
            daemon=True,
        )
        self._tts_thread.start()

    def _tts_worker(
        self,
        text: str,
        generation: int | None = None,
        stop_event: threading.Event | None = None,
        trace: VoiceTurnTrace | None = None,
    ) -> None:
        started = time.perf_counter()
        stop_event = stop_event or threading.Event()

        def _on_sentence(_sentence: str) -> None:
            if generation is not None and not self._is_current(generation):
                stop_event.set()

        try:
            result = self.tts.speak(
                text,
                player=self.player,
                stop_event=stop_event,
                on_sentence=_on_sentence,
            )
            if trace is not None:
                trace.mark_tts(result, chars=len(text))
            self.bus.publish(
                Event(
                    type="voice.spoken",
                    summary="Respuesta de voz reproducida" if result.get("ok") else "TTS falló",
                    severity="info" if result.get("ok") else "warning",
                    data={
                        "ok": result.get("ok"),
                        "error": result.get("error", ""),
                        "latency_ms": result.get("latency_ms", 0),
                        "duration_ms": int((time.perf_counter() - started) * 1000),
                        "first_synth_ms": result.get("first_synth_ms"),
                        "first_audio_ms": result.get("first_audio_ms"),
                        "synth_total_ms": result.get("synth_total_ms"),
                        "playback_ms": result.get("playback_ms"),
                        "tts_chars": len(text),
                        "turn_id": trace.turn_id if trace else "",
                        "interrupted": bool(trace.interrupted) if trace else False,
                    },
                )
            )
            if trace is not None:
                self._publish_trace(trace, "spoken")
        except Exception as exc:
            self._last_error = f"{type(exc).__name__}: {exc}"
            if trace is not None:
                self._publish_trace(trace, "tts_error")
            self.bus.publish(
                Event(
                    type="voice.error",
                    summary=f"TTS falló: {truncate(self._last_error, 200)}",
                    severity="warning",
                    data={"turn_id": trace.turn_id if trace else ""},
                )
            )
        finally:
            with self._lock:
                current = generation is None or generation == self._generation
            if current:
                self._tts_done.set()

    def _start_stream_tts(
        self,
        *,
        barge_in: bool = True,
        generation: int | None = None,
        trace: VoiceTurnTrace | None = None,
    ) -> queue.Queue[str | None] | None:
        """Arranca el TTS antes de que el modelo termine de responder."""
        if generation is not None and not self._is_current(generation):
            return None
        if not self.tts.available:
            return None
        self._stop_speaking(cancel_generation=False, keep_barge=True)
        self._drain_audio()
        self._echo.reset()
        if self._seg_barge is not None:
            self._seg_barge.reset(reset_vad=True)
        stop_event = threading.Event()
        self._tts_stop = stop_event
        self._tts_done.clear()
        self._tts_barge_allowed = bool(self.config.voice.barge_in and barge_in)
        self._listen_after_tts = False
        self._tts_generation = generation
        self._tts_started_at = time.time()
        self._set_state("speaking")
        tts_queue: queue.Queue[str | None] = queue.Queue()
        self._tts_thread = threading.Thread(
            target=self._tts_stream_worker,
            args=(tts_queue, generation, stop_event, trace),
            name="jarvis-tts-stream",
            daemon=True,
        )
        self._tts_thread.start()
        return tts_queue

    def _tts_stream_worker(
        self,
        tts_queue: queue.Queue[str | None],
        generation: int | None = None,
        stop_event: threading.Event | None = None,
        trace: VoiceTurnTrace | None = None,
    ) -> None:
        started = time.perf_counter()
        stop_event = stop_event or threading.Event()
        spoken: list[str] = []
        first_synth_ms: int | None = None
        first_audio_ms: int | None = None
        synth_total_ms = 0
        playback_ms = 0
        last_error = ""

        def _on_sentence(_sentence: str) -> None:
            if generation is not None and not self._is_current(generation):
                stop_event.set()

        try:
            while not stop_event.is_set():
                try:
                    item = tts_queue.get(timeout=0.1)
                except queue.Empty:
                    if generation is not None and not self._is_current(generation):
                        break
                    continue
                if item is None:
                    break
                if generation is not None and not self._is_current(generation):
                    stop_event.set()
                    break
                call_started = time.perf_counter()
                result = self.tts.speak(
                    item,
                    player=self.player,
                    stop_event=stop_event,
                    on_sentence=_on_sentence,
                )
                if first_synth_ms is None and result.get("first_synth_ms") is not None:
                    first_synth_ms = int(
                        (call_started - started) * 1000 + int(result["first_synth_ms"])
                    )
                if first_audio_ms is None and result.get("first_audio_ms") is not None:
                    first_audio_ms = int(
                        (call_started - started) * 1000 + int(result["first_audio_ms"])
                    )
                synth_total_ms += int(result.get("synth_total_ms") or 0)
                playback_ms += int(result.get("playback_ms") or 0)
                if result.get("ok"):
                    spoken.append(item)
                else:
                    last_error = str(result.get("error") or "no se reprodujo audio")
                    break
                if stop_event.is_set():
                    break
            result = {
                "ok": bool(spoken),
                "spoken": " ".join(spoken),
                "error": "" if spoken else (last_error or "no se reprodujo audio"),
                "latency_ms": int((time.perf_counter() - started) * 1000),
                "first_synth_ms": first_synth_ms,
                "first_audio_ms": first_audio_ms,
                "synth_total_ms": synth_total_ms,
                "playback_ms": playback_ms,
            }
            chars = sum(len(item) for item in spoken)
            if trace is not None:
                trace.mark_tts(result, chars=chars)
            self.bus.publish(
                Event(
                    type="voice.spoken",
                    summary="Respuesta de voz reproducida" if result["ok"] else "TTS falló",
                    severity="info" if result["ok"] else "warning",
                    data={
                        "ok": result["ok"],
                        "error": result["error"],
                        "latency_ms": result["latency_ms"],
                        "duration_ms": int((time.perf_counter() - started) * 1000),
                        "first_synth_ms": result["first_synth_ms"],
                        "first_audio_ms": result["first_audio_ms"],
                        "synth_total_ms": result["synth_total_ms"],
                        "playback_ms": result["playback_ms"],
                        "tts_chars": chars,
                        "streaming": True,
                        "turn_id": trace.turn_id if trace else "",
                        "interrupted": bool(trace.interrupted) if trace else False,
                    },
                )
            )
            if trace is not None:
                self._publish_trace(trace, "spoken")
        except Exception as exc:
            self._last_error = f"{type(exc).__name__}: {exc}"
            if trace is not None:
                self._publish_trace(trace, "tts_error")
            self.bus.publish(
                Event(
                    type="voice.error",
                    summary=f"TTS falló: {truncate(self._last_error, 200)}",
                    severity="warning",
                    data={"turn_id": trace.turn_id if trace else ""},
                )
            )
        finally:
            with self._lock:
                current = generation is None or generation == self._generation
            if current:
                self._tts_done.set()

    def _stop_speaking(
        self,
        *,
        cancel_generation: bool = False,
        keep_barge: bool = False,
        join: bool = False,
    ) -> None:
        if cancel_generation:
            with self._lock:
                self._generation += 1
            self._cancel_processing()
        self._tts_stop.set()
        try:
            self.player.stop()
        except Exception:
            pass
        thread = self._tts_thread
        if join and thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=0.7)
        # En el hilo controlador no se espera al TTS: abortar el stream ya
        # detiene el audio y la transición a LISTENING debe ser inmediata.
        if thread is None or not thread.is_alive():
            self._tts_thread = None
        self._tts_done.clear()
        self._tts_barge_allowed = False
        self._listen_after_tts = False
        self._tts_generation = None
        if not keep_barge:
            self._reset_barge()

    def stop_speaking(self) -> dict[str, Any]:
        was_busy = self._state in {"speaking", "processing", "interrupted"}
        was_speaking = self._state == "speaking"
        self._stop_speaking(cancel_generation=True)
        if was_busy:
            self._set_state("idle")
        if was_speaking:
            self.bus.publish(Event(type="voice.stop", summary="Respuesta de voz interrumpida"))
        return {"ok": True, "stopped": was_speaking, "state": self._state}

    # ------------------------------------------------------------------- controls
    def status(self) -> dict[str, Any]:
        return {
            **self._status.to_dict(),
            "state": self._state,
            "muted": self._muted,
            "last_wake_ts": self._last_wake_ts,
            "last_instruction": self._last_instruction,
            "last_response": self._last_response,
            "last_trace": self._last_trace,
            "error": self._last_error,
            "tts": self.tts.status(),
            "output": self.player.status(),
            "stt": self.stt.status(),
            "wake": self.wake.status() if self.wake else {"available": False},
            "vad": self.vad.status() if self.vad else {"engine": "silero-onnx", "available": False},
            "microphone": self.mic.status(),
            "input_device": self.config.voice.input_device,
            "audio_level": round(float(self._audio_level), 3),
            "audio_ring": {
                "frames": len(self._audio_ring),
                "seconds": round(len(self._audio_ring) * 0.032, 2),
            },
            "brain": self.brain.status(),
            "endpointing": {
                "silence_ms": self.config.voice.silence_ms,
                "pre_roll_ms": self.config.voice.pre_roll_ms,
                "vad_threshold": self.config.voice.vad_threshold,
                "min_speech_ms": self.config.voice.min_speech_ms,
                "max_utterance_seconds": self.config.voice.max_utterance_seconds,
            },
            "barge_in": {
                "enabled": self.config.voice.barge_in,
                "min_speech_ms": self.config.voice.barge_in_min_speech_ms,
                "threshold": self.config.voice.barge_in_threshold,
                "start_guard_ms": self.config.voice.barge_in_start_guard_ms,
                "active": self._barge_capture_active,
                "last_at": self._last_barge_at,
                "generation": self._generation,
                "echo": self._echo.status(),
            },
            "devices": list_audio_devices() if not self.mic.running else None,
            "privacy": {
                "local_wake_detection": True,
                "save_audio": False,
                "exact_keyword_fallback": self.config.voice.exact_keyword_fallback,
            },
        }

    def mute(self, muted: bool) -> dict[str, Any]:
        if not self.config.voice.enabled:
            return {"ok": False, "error": "La voz está desactivada"}
        self._muted = bool(muted)
        if self._muted:
            self._stop_speaking(cancel_generation=True)
            try:
                self.mic.stop()
            except Exception:
                pass
            self._drain_audio()
            self._set_state("muted")
        else:
            try:
                self.mic.start()
            except Exception as exc:
                self._last_error = f"{type(exc).__name__}: {exc}"
                self._set_state("unavailable", error=self._last_error)
                return {"ok": False, "error": self._last_error}
            self._set_state("idle")
        self.bus.publish(
            Event(
                type="voice.mute",
                summary="Micrófono silenciado" if self._muted else "Micrófono activado",
                data={"muted": self._muted},
            )
        )
        return {"ok": True, "muted": self._muted, "status": self.status()}

    # ------------------------------------------------------------ microphone select
    def input_devices(self) -> list[dict[str, Any]]:
        """Lista los micrófonos disponibles y marca el que se está usando."""
        return available_input_devices(self.config.voice.input_device)

    def set_input_device(self, device: str | int | None) -> dict[str, Any]:
        """Cambia el micrófono en caliente sin reiniciar JARVIS.

        ``None``, ``""`` o ``"default"`` vuelven al micrófono predeterminado
        del sistema. Si el nuevo dispositivo no se puede abrir se restaura el
        anterior.
        """
        desired: str | int | None = None if device in (None, "", "default") else device
        with self._device_lock:
            try:
                info = describe_input_device(desired)
            except Exception as exc:
                return {"ok": False, "error": f"Micrófono no disponible: {exc}"}
            previous = self.config.voice.input_device
            was_running = self.mic.running
            if was_running:
                try:
                    self.mic.stop()
                except Exception:
                    pass
            self.config.voice.input_device = desired
            if was_running:
                try:
                    self.mic.start()
                except Exception as exc:
                    self.config.voice.input_device = previous
                    try:
                        self.mic.start()
                    except Exception:
                        pass
                    self._last_error = f"{type(exc).__name__}: {exc}"
                    return {"ok": False, "error": f"No se pudo abrir el micrófono: {exc}"}
                for segmenter in (self._seg_keyword, self._seg_command, self._seg_barge):
                    if segmenter is not None:
                        try:
                            segmenter.reset(reset_vad=True)
                        except Exception:
                            pass
                self._reset_barge()
                reset_wake = getattr(self.wake, "reset", None)
                if callable(reset_wake):
                    try:
                        reset_wake()
                    except Exception:
                        pass
                self._drain_audio()
                if self._state not in {"speaking", "muted", "disabled", "stopped"}:
                    self._set_state("idle")
            self._last_error = ""
            self.bus.publish(
                Event(
                    type="voice.device",
                    summary=f"Micrófono cambiado: {info['name']}",
                    data={
                        "input_device": desired,
                        "device": info,
                        "microphone": self.mic.status(),
                    },
                )
            )
            return {
                "ok": True,
                "input_device": desired,
                "device": info,
                "microphone": self.mic.status(),
                "devices": self.input_devices(),
            }

    def speak(self, text: str, wait: bool = True) -> dict[str, Any]:
        if not self.config.voice.enabled:
            return {"ok": False, "error": "La voz está desactivada"}
        if not text.strip():
            return {"ok": False, "error": "texto vacío"}
        if not self.tts.available:
            return {"ok": False, "error": self.tts.status().get("error", "TTS no disponible")}
        if self._muted:
            return {"ok": False, "error": "El micrófono está silenciado; desmutea para hablar"}
        self._start_tts(text, barge_in=False, generation=None)
        if wait and self._tts_thread:
            self._tts_thread.join(timeout=90.0)
            self._set_state("idle")
        return {"ok": True, "text": text, "voice": self.config.voice.tts_voice}

    def listen_once(self, timeout: float = 20.0) -> dict[str, Any]:
        if not self.config.voice.enabled:
            return {"ok": False, "error": "La voz está desactivada"}
        if self._muted:
            return {"ok": False, "error": "El micrófono está silenciado"}
        if self._state not in {"idle", "follow_up"}:
            return {"ok": False, "error": f"El asistente está ocupado ({self._state})"}
        self._stop_speaking(cancel_generation=True)
        self._drain_audio()
        self._reset_barge()
        self._manual_result = queue.Queue(maxsize=1)
        self._manual_request = True
        self._history_since = time.time()
        self._listen_deadline = time.time() + max(3.0, timeout)
        if self._seg_command:
            self._seg_command.reset(reset_vad=True)
        self._set_state("listening")
        self.bus.publish(Event(type="voice.listen", summary="Escucha manual solicitada"))
        try:
            return self._manual_result.get(timeout=max(3.0, timeout + 2.0))
        except queue.Empty:
            self._manual_request = False
            self._set_state("idle")
            return {"ok": False, "error": "timeout esperando voz"}

    def _finish_manual(self, result: dict[str, Any]) -> None:
        self._manual_request = False
        try:
            self._manual_result.put_nowait(result)
        except queue.Full:
            pass

    def stop_all(self) -> dict[str, Any]:
        self.shutdown()
        return {"ok": True, "status": self.status()}
