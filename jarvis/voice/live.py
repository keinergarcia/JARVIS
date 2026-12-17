"""Conversación de voz en tiempo real (modo Live) sobre WebSocket bidireccional.

Implementa el cliente del protocolo de audio en streaming de Gemini (Live API,
``BidiGenerateContent``), el equivalente de "Live de ChatGPT" para una clave de
Gemini. El diseño preserva la filosofía del proyecto:

- La palabra de activación (Vosk) sigue siendo **local**: no se transmite
  audio hasta que se detecta «JARVIS».
- Este módulo solo se usa cuando ``voice.live.enabled`` es verdadero.
- No sustituye al pipeline local (Vosk → Silero → Whisper → Piper): convive
  con él detrás de una bandera de configuración.

El cliente tiende un puente entre el bucle asyncio del WebSocket y el modelo de
hilos del ``VoiceManager`` mediante colas ``queue.Queue`` (thread-safe) y un
evento de parada. La salida de audio se entrega por callback como PCM16 crudo;
la reproducción la gestiona quien lo consuma (el ``VoiceManager``).
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import queue
import threading
import time
from typing import Any, Callable

import numpy as np

from ..config import JarvisConfig
from ..logging_setup import get_logger
from .. import secretstore

log = get_logger("voice.live")

# Salida de audio por defecto del modelo (PCM16 mono). El mimeType real lo
# indica por mensaje; este valor es solo el fallback.
DEFAULT_OUT_RATE = 24000


class GeminiLiveSession:
    """Sesión bidireccional de audio con Gemini Live API.

    Uso:

        session = GeminiLiveSession(config, on_audio=..., on_event=...)
        session.start()               # conecta en un hilo propio
        session.send_audio(pcm16k)    # PCM float32 16 kHz mono
        session.send_text("hola")     # turno de texto (opcional)
        session.stop()                # cierra la sesión
    """

    def __init__(
        self,
        config: JarvisConfig,
        *,
        on_audio: Callable[[bytes, int], None] | None = None,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.config = config
        self.live = config.voice.live
        self.on_audio = on_audio
        self.on_event = on_event
        self._key = self._resolve_key()
        self._in_queue: queue.Queue[np.ndarray] = queue.Queue(maxsize=400)
        self._ctrl_queue: queue.Queue[str] = queue.Queue(maxsize=200)
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._ws: Any = None
        self._loop_ref: Any = None
        self._connected = False
        self._playing = False
        self._output_rate = DEFAULT_OUT_RATE
        self.error = ""
        self._last_event: dict[str, Any] = {}
        # Contadores de diagnóstico (visibles en status()).
        self._frames_in = 0
        self._frames_sent = 0
        self._bytes_sent = 0
        self._audio_chunks = 0
        self._messages_in = 0
        self._last_transcript = ""
        self._user_text = ""
        self._response_text = ""
        # Configuración por sesión (la prepara el VoiceManager antes de start()).
        self._tools: list[dict[str, Any]] | None = None
        self._system_instruction: str | None = None
        self._session_has_system = False

    # ------------------------------------------------------------------ key
    def _resolve_key(self) -> str:
        env = getattr(self.live, "api_key_env", "") or ""
        if env and os.environ.get(env):
            return os.environ[env]
        stored = secretstore.get("gemini_api_key")
        if stored:
            return stored
        return ""

    @property
    def available(self) -> bool:
        return bool(self._key)

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def playing(self) -> bool:
        return self._playing

    @property
    def output_rate(self) -> int:
        return self._output_rate

    def configure(
        self,
        *,
        system_instruction: str | None = None,
        tools: list[dict[str, Any]] | None = None,
    ) -> None:
        """Configura la próxima sesión: instrucción de sistema y herramientas."""
        self._system_instruction = system_instruction
        self._tools = tools or None

    # --------------------------------------------------------------- lifecycle
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        if not self._key:
            self.error = "Sin API key para el modo Live (configura voice.live.api_key_env o el secretstore)"
            self._emit({"type": "error", "error": self.error})
            return
        self._stop.clear()
        self._ready.clear()
        self._connected = False
        self._playing = False
        self._frames_in = 0
        self._frames_sent = 0
        self._bytes_sent = 0
        self._audio_chunks = 0
        self._messages_in = 0
        self._last_transcript = ""
        self._user_text = ""
        self._response_text = ""
        self._drain_queues()
        self._thread = threading.Thread(target=self._run, name="jarvis-live", daemon=True)
        self._thread.start()

    def _drain_queues(self) -> None:
        for q in (self._in_queue, self._ctrl_queue):
            try:
                while True:
                    q.get_nowait()
            except queue.Empty:
                pass

    def _run(self) -> None:
        try:
            asyncio.run(self._async_run())
        except Exception as exc:  # pragma: no cover - defensivo
            self.error = f"{type(exc).__name__}: {exc}"
            self._emit({"type": "error", "error": self.error})

    async def _async_run(self) -> None:
        import websockets

        self._loop_ref = asyncio.get_running_loop()
        url = f"{self.live.base_url}?key={self._key}"
        self.error = ""
        try:
            async with websockets.connect(
                url,
                open_timeout=20,
                max_size=8 * 1024 * 1024,
                ping_interval=20,
            ) as ws:
                self._ws = ws
                await ws.send(json.dumps(self._setup_payload(), ensure_ascii=False))
                # Esperar setupComplete (o error) antes de enviar audio.
                while not self._stop.is_set():
                    msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=30))
                    if "setupComplete" in msg:
                        self._connected = True
                        self._ready.set()
                        log.info("Live conectado: %s (voz %s)", self.live.model, self.live.voice)
                        self._emit({"type": "ready", "model": self.live.model})
                        break
                    if "error" in msg:
                        raise RuntimeError(json.dumps(msg, ensure_ascii=False)[:400])
                if self._stop.is_set():
                    return
                sender = asyncio.create_task(self._sender(ws))
                receiver = asyncio.create_task(self._receiver(ws))
                await asyncio.wait({sender, receiver}, return_when=asyncio.FIRST_COMPLETED)
                for task in (sender, receiver):
                    if not task.done():
                        task.cancel()
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
            log.warning("Live error: %s", self.error)
            self._emit({"type": "error", "error": self.error})
        finally:
            self._connected = False
            self._playing = False
            self._ws = None
            self._ready.set()
            self._emit({"type": "closed"})

    def _model_ref(self) -> str:
        model = (self.live.model or "").strip()
        if model and not model.startswith(("models/", "publishers/", "tunedModels/")):
            model = f"models/{model}"
        return model

    def _setup_payload(self) -> dict[str, Any]:
        system_text = self._system_instruction or self.live.system_prompt
        payload: dict[str, Any] = {
            "setup": {
                "model": self._model_ref(),
                "generationConfig": {
                    "responseModalities": ["AUDIO"],
                    "speechConfig": {
                        "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": self.live.voice}}
                    },
                    "temperature": float(self.live.temperature),
                },
                "systemInstruction": {
                    "parts": [{"text": system_text}]
                },
                # Transcripción de la respuesta hablada (para memoria/historial).
                "outputAudioTranscription": {},
            }
        }
        if self._tools:
            payload["setup"]["tools"] = [{"functionDeclarations": self._tools}]
        if self.live.vad_enabled:
            payload["setup"]["realtimeInputConfig"] = {
                "automaticActivityDetection": {
                    "disabled": False,
                    "startOfSpeechSensitivity": self.live.vad_start_sensitivity,
                    "endOfSpeechSensitivity": self.live.vad_end_sensitivity,
                    "prefixPaddingMs": int(self.live.vad_prefix_padding_ms),
                    "silenceDurationMs": int(self.live.vad_silence_duration_ms),
                }
            }
        return payload

    # ------------------------------------------------------------ entrada (mic)
    def send_audio(self, pcm: np.ndarray) -> None:
        """Encela un frame de micrófono (float32 16 kHz mono) para transmitir.

        No exige conexión lista: el audio que llega mientras el WebSocket aún
        está conectando se acumula y se envía en cuanto llega ``setupComplete``.
        Así no se pierde la primera palabra del usuario tras la wake word.
        """
        try:
            self._in_queue.put_nowait(np.ascontiguousarray(pcm, dtype=np.float32))
            self._frames_in += 1
        except queue.Full:
            pass

    def send_text(self, text: str) -> None:
        """Envía un turno de texto (por ejemplo el resto de la orden tras la wake)."""
        text = (text or "").strip()
        if not text:
            return
        payload = json.dumps(
            {
                "clientContent": {
                    "turns": [{"role": "user", "parts": [{"text": text}]}],
                    "turnComplete": True,
                }
            },
            ensure_ascii=False,
        )
        try:
            self._ctrl_queue.put_nowait(payload)
        except queue.Full:
            pass

    def send_tool_response(self, call_id: str, name: str, result: dict[str, Any] | str) -> None:
        """Devuelve al modelo el resultado de una herramienta llamada por ``toolCall``."""
        response = result if isinstance(result, dict) else {"result": str(result)}
        payload = json.dumps(
            {
                "toolResponse": {
                    "functionResponses": [
                        {"id": call_id, "name": name, "response": response}
                    ]
                }
            },
            ensure_ascii=False,
        )
        try:
            self._ctrl_queue.put_nowait(payload)
        except queue.Full:
            pass

    # ------------------------------------------------------------------- send
    async def _sender(self, ws: Any) -> None:
        pending = bytearray()
        last_flush = time.monotonic()
        rate = int(self.live.input_samplerate)
        while not self._stop.is_set():
            # Turnos de control (texto) con prioridad.
            try:
                while True:
                    payload = self._ctrl_queue.get_nowait()
                    await ws.send(payload)
            except queue.Empty:
                pass
            # Acumular audio del micrófono y enviarlo en ráfagas ~50 ms.
            try:
                while True:
                    frame = self._in_queue.get_nowait()
                    pcm16 = (np.clip(frame, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()
                    pending += pcm16
            except queue.Empty:
                pass
            now = time.monotonic()
            max_chunk = max(3200, rate * 2 // 5)  # ~200 ms de PCM16 por mensaje
            if pending and (len(pending) >= max_chunk or now - last_flush >= 0.05):
                while pending:
                    take = min(max_chunk, len(pending))
                    # Si es el último trozo parcial y aún no toca vaciar, esperar.
                    if take < max_chunk and now - last_flush < 0.05:
                        break
                    chunk = bytes(pending[:take])
                    del pending[:take]
                    b64 = base64.b64encode(chunk).decode("ascii")
                    await ws.send(
                        json.dumps(
                            {
                                "realtimeInput": {
                                    "audio": {
                                        "mimeType": f"audio/pcm;rate={rate}",
                                        "data": b64,
                                    }
                                }
                            }
                        )
                    )
                    self._bytes_sent += len(chunk)
                    self._frames_sent += max(1, len(chunk) // 1024)
                    last_flush = time.monotonic()
                    now = last_flush
            await asyncio.sleep(0.02)

    # ---------------------------------------------------------------- receive
    async def _receiver(self, ws: Any) -> None:
        while not self._stop.is_set():
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=float(self.live.timeout_seconds))
            except asyncio.TimeoutError:
                self._emit({"type": "timeout"})
                continue
            except Exception:
                return
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue
            self._messages_in += 1
            if "serverContent" in msg:
                self._handle_server_content(msg["serverContent"])
            elif "toolCall" in msg:
                calls = (msg.get("toolCall") or {}).get("functionCalls") or []
                if calls:
                    self._emit({"type": "tool_call", "calls": calls})
            elif "setupComplete" in msg:
                continue
            elif "voiceActivity" in msg:
                self._emit({"type": "voice_activity", "data": msg.get("voiceActivity")})
            elif "goAway" in msg:
                self._emit({"type": "goaway", "data": msg.get("goAway", {})})
                return
            elif "error" in msg:
                self._emit({"type": "error", "error": json.dumps(msg, ensure_ascii=False)[:400]})

    def _handle_server_content(self, sc: dict[str, Any]) -> None:
        input_tr = sc.get("inputTranscription") or {}
        if input_tr.get("text"):
            chunk = str(input_tr.get("text"))
            self._user_text += chunk
            self._last_transcript = self._user_text
            self._emit({"type": "input_transcription", "text": chunk})
        output_tr = sc.get("outputTranscription") or {}
        if output_tr.get("text"):
            chunk = str(output_tr.get("text"))
            self._response_text += chunk
            self._emit({"type": "output_transcription", "text": chunk})
        if sc.get("interrupted"):
            self._playing = False
            self._emit({"type": "interrupted"})
        model_turn = sc.get("modelTurn") or {}
        for part in model_turn.get("parts", []):
            inline = part.get("inlineData") or {}
            mime = str(inline.get("mimeType", ""))
            data = inline.get("data", "")
            if not data:
                continue
            raw = base64.b64decode(data)
            if "audio" in mime:
                if "rate=" in mime:
                    try:
                        self._output_rate = int(mime.split("rate=")[1].split(";")[0])
                    except (IndexError, ValueError):
                        pass
                self._playing = True
                self._audio_chunks += 1
                if self.on_audio is not None:
                    try:
                        self.on_audio(raw, self._output_rate)
                    except Exception as exc:  # la reproducción nunca tumba la sesión
                        log.debug("on_audio falló: %s", exc)
        if sc.get("turnComplete"):
            self._playing = False
            self._emit({"type": "turn_complete"})

    # --------------------------------------------------------------- controls
    def stop(self) -> None:
        self._stop.set()
        ws = self._ws
        loop = self._loop_ref
        if ws is not None and loop is not None:
            try:
                # Cerrar la conexión desde otro hilo es seguro en websockets.
                asyncio.run_coroutine_threadsafe(self._close_ws(ws), loop)
            except Exception:
                pass

    async def _close_ws(self, ws: Any) -> None:
        try:
            await ws.close()
        except Exception:
            pass

    def wait_ready(self, timeout: float = 20.0) -> bool:
        return self._ready.wait(timeout) and self._connected

    # ------------------------------------------------------------------ status
    def status(self) -> dict[str, Any]:
        return {
            "provider": self.live.provider,
            "model": self.live.model,
            "voice": self.live.voice,
            "enabled": self.live.enabled,
            "key_configured": bool(self._key),
            "connected": self._connected,
            "playing": self._playing,
            "output_rate": self._output_rate,
            "error": self.error,
            "last_event": self._last_event,
            "stats": {
                "frames_in": self._frames_in,
                "frames_sent": self._frames_sent,
                "bytes_sent": self._bytes_sent,
                "audio_chunks": self._audio_chunks,
                "messages_in": self._messages_in,
                "queued": self._in_queue.qsize(),
            },
            "last_transcript": self._last_transcript,
        }

    def _emit(self, event: dict[str, Any]) -> None:
        self._last_event = event
        if self.on_event is not None:
            try:
                self.on_event(event)
            except Exception:
                pass
