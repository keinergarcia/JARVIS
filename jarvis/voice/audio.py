from __future__ import annotations

import io
import threading
import time
import wave
from dataclasses import dataclass
from typing import Any, Callable

import numpy as np
import sounddevice as sd
from scipy.signal import resample_poly

from ..config import JarvisConfig
from ..logging_setup import get_logger

log = get_logger("voice.audio")
TARGET_RATE = 16000


@dataclass(slots=True)
class AudioDevice:
    index: int
    name: str
    inputs: int
    outputs: int
    default_samplerate: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "name": self.name,
            "inputs": self.inputs,
            "outputs": self.outputs,
            "default_samplerate": self.default_samplerate,
        }


def list_audio_devices() -> dict[str, Any]:
    devices = []
    try:
        default_in, default_out = sd.default.device
        for index, device in enumerate(sd.query_devices()):
            devices.append(
                AudioDevice(
                    index=index,
                    name=str(device["name"]),
                    inputs=int(device["max_input_channels"]),
                    outputs=int(device["max_output_channels"]),
                    default_samplerate=float(device["default_samplerate"]),
                ).to_dict()
            )
        return {
            "devices": devices,
            "default_input": default_in,
            "default_output": default_out,
            "hostapi": [dict(item) for item in sd.query_hostapis()],
        }
    except Exception as exc:
        return {"devices": devices, "error": f"{type(exc).__name__}: {exc}"}


def _hostapi_rank(device: dict[str, Any]) -> int:
    """Prefiere DirectSound/WASAPI sobre MME cuando el nombre se repite.

    MME expone nombres truncados y, en esta máquina, el endpoint MME de Sonar
    quedaba sin ruta audible. DirectSound es el que usa Windows realmente.
    """
    try:
        name = str(sd.query_hostapis(int(device["hostapi"]))["name"]).casefold()
    except Exception:
        return 9
    if "directsound" in name:
        return 0
    if "wasapi" in name:
        return 1
    if "mme" in name:
        return 2
    return 3


def resolve_device(value: str | int | None, kind: str) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, int):
        return value
    text = str(value).strip()
    try:
        return int(text)
    except ValueError:
        pass
    target = text.casefold()
    devices = sd.query_devices()
    candidates = []
    for index, device in enumerate(devices):
        name = str(device["name"])
        if target in name.casefold():
            if kind == "input" and int(device["max_input_channels"]) > 0:
                candidates.append(index)
            elif kind == "output" and int(device["max_output_channels"]) > 0:
                candidates.append(index)
    if not candidates:
        raise ValueError(f"No se encontró dispositivo de {kind}: {value!r}")
    if len(candidates) > 1:
        candidates.sort(key=lambda index: (_hostapi_rank(devices[index]), index))
    return candidates[0]


def write_wav_pcm(pcm: np.ndarray, sample_rate: int, path: str) -> None:
    data = np.clip(pcm, -1.0, 1.0)
    int16 = (data * 32767.0).astype(np.int16)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(int16.tobytes())


def read_wav(path: str, target_rate: int = TARGET_RATE) -> tuple[np.ndarray, int]:
    with wave.open(path, "rb") as wf:
        channels = wf.getnchannels()
        width = wf.getsampwidth()
        rate = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    if width != 2:
        raise ValueError("Solo se admiten WAV PCM de 16 bits")
    audio = np.frombuffer(raw, dtype=np.int16)
    if channels > 1:
        audio = audio.reshape(-1, channels)[:, 0]
    pcm = audio.astype(np.float32) / 32768.0
    if rate != target_rate:
        pcm = resample_poly(pcm, target_rate, rate).astype(np.float32)
        rate = target_rate
    return np.ascontiguousarray(pcm), rate


class Microphone:
    def __init__(
        self,
        config: JarvisConfig,
        on_frame: Callable[[np.ndarray], None],
    ) -> None:
        self.config = config
        self.on_frame = on_frame
        self._stream: sd.InputStream | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self.device: int | None = None
        self.samplerate = TARGET_RATE
        self.actual_name = ""
        self.error = ""

    def start(self) -> None:
        with self._lock:
            if self._stream is not None:
                return
            self.error = ""
            try:
                self.device = resolve_device(self.config.voice.input_device, "input")
                info = sd.query_devices(self.device, "input")
                if int(info["max_input_channels"]) < 1:
                    raise RuntimeError("El dispositivo seleccionado no tiene entrada")
                self.actual_name = str(info["name"])
                rate = TARGET_RATE
                try:
                    sd.check_input_settings(
                        device=self.device, channels=1, dtype="float32", samplerate=TARGET_RATE
                    )
                except Exception:
                    rate = int(float(info["default_samplerate"]))
                self.samplerate = rate
                self._stop.clear()
                self._stream = sd.InputStream(
                    device=self.device,
                    samplerate=rate,
                    channels=1,
                    dtype="float32",
                    blocksize=512,
                    callback=self._callback,
                )
                self._stream.start()
                log.info("micrófono abierto: %s (%s Hz)", self.actual_name, rate)
            except Exception as exc:
                self._stream = None
                self.error = f"{type(exc).__name__}: {exc}"
                raise

    def _callback(self, indata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
        if self._stop.is_set() or self.on_frame is None:
            return
        try:
            if status:
                log.debug("audio status: %s", status)
            audio = np.asarray(indata, dtype=np.float32).reshape(-1)
            if self.samplerate != TARGET_RATE:
                audio = resample_poly(audio, TARGET_RATE, self.samplerate).astype(np.float32)
            gain = float(getattr(self.config.voice, "input_gain", 1.0))
            if gain != 1.0:
                audio = np.clip(audio * gain, -1.0, 1.0)
            self.on_frame(np.ascontiguousarray(audio))
        except Exception as exc:
            log.debug("callback de micrófono falló: %s", exc)

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            stream = self._stream
            self._stream = None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass
        log.info("micrófono cerrado")

    @property
    def running(self) -> bool:
        return self._stream is not None

    def status(self) -> dict[str, Any]:
        return {
            "running": self.running,
            "device": self.device,
            "name": self.actual_name,
            "samplerate": self.samplerate,
            "gain": float(getattr(self.config.voice, "input_gain", 1.0)),
            "error": self.error,
        }


class AudioPlayer:
    def __init__(self, config: JarvisConfig) -> None:
        self.config = config
        self.device = resolve_device(config.voice.output_device, "output")
        self._lock = threading.Lock()
        self._stream: sd.OutputStream | None = None
        self.echo_guard: Any = None

    def play_pcm(
        self,
        pcm: np.ndarray,
        sample_rate: int,
        *,
        volume: float = 1.0,
        stop_event: threading.Event | None = None,
        on_first_audio: Callable[[], None] | None = None,
    ) -> bool:
        if pcm is None or len(pcm) == 0:
            return False
        stop_event = stop_event or threading.Event()
        pcm = np.asarray(pcm, dtype=np.float32).reshape(-1)
        if volume != 1.0:
            pcm = pcm * float(volume)
        pcm = np.clip(pcm, -1.0, 1.0)
        rate = sample_rate
        try:
            sd.check_output_settings(
                device=self.device, channels=1, dtype="float32", samplerate=sample_rate
            )
        except Exception:
            try:
                info = sd.query_devices(self.device, "output")
                target = int(float(info["default_samplerate"]))
                pcm = resample_poly(pcm, target, sample_rate).astype(np.float32)
                rate = target
            except Exception as exc:
                log.warning("salida de audio no válida: %s", exc)
                return False
        chunk = 1024
        try:
            stream = sd.OutputStream(
                device=self.device,
                samplerate=rate,
                channels=1,
                dtype="float32",
                blocksize=chunk,
            )
            with self._lock:
                self._stream = stream
            try:
                with stream:
                    first_block = True
                    for offset in range(0, len(pcm), chunk):
                        if stop_event.is_set():
                            return False
                        block = pcm[offset : offset + chunk]
                        if self.echo_guard is not None:
                            self.echo_guard.add_reference(block, rate)
                        stream.write(block)
                        if first_block:
                            first_block = False
                            if on_first_audio is not None:
                                try:
                                    on_first_audio()
                                except Exception:
                                    pass
            finally:
                with self._lock:
                    if self._stream is stream:
                        self._stream = None
            return not stop_event.is_set()
        except Exception as exc:
            log.warning("reproducción falló: %s", exc)
            return False
        finally:
            with self._lock:
                if self._stream is not None and not self._stream.active:
                    self._stream = None

    def stop(self) -> None:
        # Do not hold the lock while aborting: play_pcm holds it only to
        # publish the stream handle, and abort() must be able to interrupt a
        # long playback immediately.
        with self._lock:
            stream = self._stream
        if stream is not None:
            try:
                stream.abort()
            except Exception:
                pass

    def status(self) -> dict[str, Any]:
        name = ""
        try:
            info = sd.query_devices(self.device, "output")
            name = str(info["name"])
        except Exception:
            pass
        return {"device": self.device, "name": name}

    def play_wav_bytes(
        self,
        wav_bytes: bytes,
        *,
        volume: float = 1.0,
        stop_event: threading.Event | None = None,
        on_first_audio: Callable[[], None] | None = None,
    ) -> bool:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            channels = wf.getnchannels()
            width = wf.getsampwidth()
            rate = wf.getframerate()
            raw = wf.readframes(wf.getnframes())
        if width != 2:
            return False
        audio = np.frombuffer(raw, dtype=np.int16)
        if channels > 1:
            audio = audio.reshape(-1, channels)[:, 0]
        pcm = audio.astype(np.float32) / 32768.0
        if self.config.voice.tts_effects:
            from .effects import apply_jarvis_voice

            pcm = apply_jarvis_voice(pcm, rate)
        return self.play_pcm(
            pcm,
            rate,
            volume=volume,
            stop_event=stop_event,
            on_first_audio=on_first_audio,
        )
