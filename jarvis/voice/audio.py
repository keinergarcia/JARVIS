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


def _hostapi_rank(device: dict[str, Any], kind: str = "input") -> int:
    """Ordena host APIs según el uso.

    Entrada: DirectSound primero (la diadema Realtek va estable por ahí).
    Salida: MME/WASAPI primero. En esta máquina el host API DirectSound
    devuelve el control de ``write`` al instante y cierra el stream antes de
    reproducir; MME y WASAPI bloquean hasta que el audio suena de verdad.
    """
    try:
        name = str(sd.query_hostapis(int(device["hostapi"]))["name"]).casefold()
    except Exception:
        return 9
    if kind == "output":
        if "mme" in name:
            return 0
        if "wasapi" in name:
            return 1
        if "directsound" in name:
            return 2
        return 3
    if "directsound" in name:
        return 0
    if "wasapi" in name:
        return 1
    if "mme" in name:
        return 2
    return 3


def _device_name_matches(target: str, name: str) -> bool:
    """¿El nombre del dispositivo corresponde al solicitado?

    MME trunca los nombres a 31 caracteres; si el nombre configurado es más
    largo, también vale cuando el nombre truncado es su prefijo.
    """
    name_low = (name or "").strip().casefold()
    if not name_low:
        return False
    if target in name_low:
        return True
    return len(name_low) >= 12 and len(target) > len(name_low) and target.startswith(name_low)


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
        if _device_name_matches(target, name):
            if kind == "input" and int(device["max_input_channels"]) > 0:
                candidates.append(index)
            elif kind == "output" and int(device["max_output_channels"]) > 0:
                candidates.append(index)
    if not candidates:
        raise ValueError(f"No se encontró dispositivo de {kind}: {value!r}")
    if len(candidates) > 1:
        candidates.sort(key=lambda index: (_hostapi_rank(devices[index], kind), index))
    return candidates[0]


def _hostapi_name(device: dict[str, Any]) -> str:
    try:
        return str(sd.query_hostapis(int(device["hostapi"]))["name"])
    except Exception:
        return ""


def describe_input_device(value: str | int | None) -> dict[str, Any]:
    """Resuelve un micrófono y devuelve su nombre, índice y frecuencia."""
    index = resolve_device(value, "input")
    if index is None:
        try:
            default_in, _ = sd.default.device
            index = int(default_in) if default_in is not None else None
        except Exception:
            index = None
    info = sd.query_devices(index, "input")
    if int(info["max_input_channels"]) < 1:
        raise ValueError("El dispositivo seleccionado no tiene entrada")
    resolved = info.get("index", index)
    return {
        "index": int(resolved) if resolved is not None else None,
        "name": str(info["name"]),
        "samplerate": float(info["default_samplerate"]),
        "hostapi": _hostapi_name(info),
    }


def _same_input_name(left: str, right: str) -> bool:
    a = left.strip().casefold()
    b = right.strip().casefold()
    if a == b:
        return True
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    if len(short) < 12:
        return False
    # MME trunca los nombres a 31 caracteres; se agrupan con su versión completa.
    return long.startswith(short) and (len(short) <= 31 or long.startswith(short + " ("))


_INPUT_SYSTEM_NAMES = (
    "asignador de sonido",
    "controlador primario",
    "sound mapper",
    "primary sound capture",
)
_INPUT_EXCLUDE_PARTS = (
    "stream",
    "chat capture",
    "mezcla est",
    "linea de entrada",
    "line input",
    "stereo input",
)
_INPUT_NAME_HINTS = (
    "micrófono",
    "microfono",
    "microphone",
    "mic ",
    "headset",
    "auricular",
)


def available_input_devices(current: str | int | None = None) -> list[dict[str, Any]]:
    """Micrófonos de entrada únicos, con el mejor índice para cada nombre.

    Agrupa los duplicados MME/DirectSound/WASAPI que expone PortAudio. Incluye
    una opción ``default`` para volver al micrófono predeterminado de Windows.
    """
    try:
        default_in, _ = sd.default.device
    except Exception:
        default_in = None
    try:
        raw = list(sd.query_devices())
    except Exception:
        return []
    entries: list[dict[str, Any]] = []
    for index, device in enumerate(raw):
        try:
            channels = int(device.get("max_input_channels", 0))
        except Exception:
            continue
        if channels < 1:
            continue
        name = str(device.get("name", "")).strip()
        low = name.casefold()
        if not name or any(token in low for token in _INPUT_SYSTEM_NAMES):
            continue
        if any(token in low for token in _INPUT_EXCLUDE_PARTS):
            continue
        if not any(token in low for token in _INPUT_NAME_HINTS):
            continue
        entries.append(
            {
                "index": index,
                "name": name,
                "hostapi": _hostapi_name(device),
                "channels": channels,
                "default_samplerate": float(device.get("default_samplerate", 0) or 0),
                "rank": _hostapi_rank(device, "input"),
            }
        )
    groups: list[dict[str, Any]] = []
    for entry in sorted(entries, key=lambda item: len(item["name"]), reverse=True):
        group = next((g for g in groups if _same_input_name(entry["name"], g["name"])), None)
        if group is None:
            group = {"name": entry["name"], "entries": []}
            groups.append(group)
        group["entries"].append(entry)

    default_index: int | None = None
    default_name = ""
    try:
        if default_in is not None:
            default_index = int(default_in)
            default_name = str(raw[default_index].get("name", ""))
    except Exception:
        default_index = None
        default_name = ""
    current_index: int | None = None
    if current not in (None, "", "default"):
        try:
            current_index = resolve_device(current, "input")
        except Exception:
            current_index = None

    result: list[dict[str, Any]] = [
        {
            "name": "Predeterminado del sistema",
            "value": "default",
            "index": default_index,
            "hostapi": "Windows",
            "channels": 1,
            "default_samplerate": 0.0,
            "default": True,
            "current": current in (None, "", "default"),
            "exclusive": False,
            "warning": "Usa el micrófono predeterminado de Windows.",
        }
    ]
    grouped: list[dict[str, Any]] = []
    for group in groups:
        items = group["entries"]
        preferred = sorted(items, key=lambda item: (item["rank"], item["index"]))[0]
        apis = sorted({item["hostapi"] for item in items if item["hostapi"]})
        indices = {item["index"] for item in items}
        names = {item["name"].strip().casefold() for item in items}
        exclusive = bool(apis) and all("wdm-ks" in api.casefold() for api in apis)
        is_default = bool(
            (default_index is not None and default_index in indices)
            or (default_name and default_name.strip().casefold() in names)
        )
        is_current = bool(
            (current_index is not None and current_index in indices)
            or (
                current not in (None, "", "default")
                and str(current).strip().casefold() in names
            )
        )
        grouped.append(
            {
                "name": group["name"],
                "value": group["name"],
                "index": preferred["index"],
                "hostapi": preferred["hostapi"],
                "channels": preferred["channels"],
                "default_samplerate": preferred["default_samplerate"],
                "default": is_default,
                "current": is_current,
                "exclusive": exclusive,
                "warning": (
                    "Solo WDM-KS: puede ser exclusivo y bloquear otras aplicaciones."
                    if exclusive
                    else ""
                ),
            }
        )
    grouped.sort(
        key=lambda item: (
            not item["current"],
            not item["default"],
            item["exclusive"],
            item["name"].casefold(),
        )
    )
    result.extend(grouped)
    return result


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
        self.device = self._resolve_output()
        self._lock = threading.Lock()
        self._stream: sd.OutputStream | None = None
        self.echo_guard: Any = None

    def _resolve_output(self) -> int | None:
        """Resuelve la salida en cada reproducción.

        Si el dispositivo configurado coincide con la salida predeterminada de
        Windows se usa ese mismo endpoint (igual que el resto de aplicaciones);
        si no, se busca por nombre. Así Sonar puede abrirse o cerrarse sin
        dejar índices de dispositivo obsoletos.
        """
        configured = self.config.voice.output_device
        if configured in (None, ""):
            return None
        try:
            return resolve_device(configured, "output")
        except Exception as exc:
            log.warning("salida configurada no disponible (%s); uso la predeterminada", exc)
            return None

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
        device = self._resolve_output()
        self.device = device
        attempts: list[tuple[int, np.ndarray]] = [(sample_rate, pcm)]
        try:
            info = sd.query_devices(device, "output")
            target = int(float(info["default_samplerate"]))
            if target != sample_rate:
                attempts.append(
                    (target, resample_poly(pcm, target, sample_rate).astype(np.float32))
                )
        except Exception:
            pass
        selected: tuple[int, int, np.ndarray] | None = None
        for candidate_rate, candidate_pcm in attempts:
            for channels in (2, 1):  # estéreo primero: compatible con Realtek 8ch
                try:
                    sd.check_output_settings(
                        device=device,
                        channels=channels,
                        dtype="float32",
                        samplerate=candidate_rate,
                    )
                    selected = (candidate_rate, channels, candidate_pcm)
                    break
                except Exception:
                    continue
            if selected is not None:
                break
        if selected is None:
            log.warning("salida de audio no válida para el dispositivo %s", device)
            return False
        rate, channels, pcm = selected
        chunk = 1024
        try:
            try:
                stream = sd.OutputStream(
                    device=device,
                    samplerate=rate,
                    channels=channels,
                    dtype="float32",
                    blocksize=chunk,
                )
            except Exception:
                if device is None:
                    raise
                # El endpoint configurado falló al abrir: usar el predeterminado.
                device = None
                self.device = None
                stream = sd.OutputStream(
                    device=None,
                    samplerate=rate,
                    channels=channels,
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
                        if channels == 2:
                            out = np.column_stack((block, block))
                        else:
                            out = block
                        stream.write(out)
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
        device = self._resolve_output()
        self.device = device
        try:
            info = sd.query_devices(device, "output")
            name = str(info["name"])
        except Exception:
            pass
        return {"device": device, "name": name}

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


class LiveAudioPlayer:
    """Reproductor de audio por streaming con un único stream persistente.

    Pensado para el modo Live (audio que llega por fragmentos): abre el
    ``OutputStream`` una sola vez y escribe los bloques según llegan, sin
    pausas artificiales entre fragmentos. ``stop()`` aborta de inmediato para
    el barge-in.
    """

    def __init__(self, config: JarvisConfig) -> None:
        self.config = config
        self._stream: sd.OutputStream | None = None
        self._rate = 0
        self._channels = 1
        self._lock = threading.Lock()
        self.echo_guard: Any = None

    @property
    def open(self) -> bool:
        return self._stream is not None

    def start(self, samplerate: int = 24000) -> bool:
        with self._lock:
            if self._stream is not None:
                return True
            device = resolve_device(self.config.voice.output_device, "output")
            target = samplerate
            try:
                info = sd.query_devices(device, "output")
                target = int(float(info["default_samplerate"]))
            except Exception:
                pass
            for channels in (2, 1):  # estéreo primero: compatible con Realtek 8ch
                try:
                    sd.check_output_settings(
                        device=device, channels=channels, dtype="float32", samplerate=target
                    )
                    stream = sd.OutputStream(
                        device=device,
                        samplerate=target,
                        channels=channels,
                        dtype="float32",
                        blocksize=1024,
                    )
                    stream.start()
                    self._stream = stream
                    self._rate = target
                    self._channels = channels
                    return True
                except Exception:
                    continue
            return False

    def write(self, pcm16: bytes, rate: int) -> None:
        with self._lock:
            stream = self._stream
            target = self._rate
            channels = self._channels
        if stream is None or not pcm16:
            return
        pcm = np.frombuffer(pcm16, dtype=np.int16).astype(np.float32) / 32768.0
        guard = self.echo_guard
        if guard is not None:
            try:
                guard.add_reference(pcm, rate)
            except Exception:
                pass
        if rate != target and len(pcm):
            pcm = resample_poly(pcm, target, rate).astype(np.float32)
        pcm = np.clip(pcm, -1.0, 1.0)
        if channels == 2:
            pcm = np.column_stack((pcm, pcm))
        try:
            stream.write(pcm)
        except Exception as exc:
            log.debug("escritura de streaming falló: %s", exc)

    def stop(self) -> None:
        with self._lock:
            stream = self._stream
            self._stream = None
        if stream is not None:
            try:
                stream.abort()
            except Exception:
                pass

    def status(self) -> dict[str, Any]:
        return {"open": self.open, "rate": self._rate, "channels": self._channels}
