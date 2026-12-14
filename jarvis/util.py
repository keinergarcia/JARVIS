from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any, Iterable

import cv2
import numpy as np


def now() -> float:
    return time.time()


def new_id(prefix: str = "") -> str:
    value = uuid.uuid4().hex[:16]
    return f"{prefix}_{value}" if prefix else value


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def truncate(text: str, limit: int, suffix: str = "…") -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - len(suffix))].rstrip() + suffix


def safe_json(value: Any) -> Any:
    """Convert values to JSON-safe structures without secrets/ndarrays."""
    if isinstance(value, np.ndarray):
        return {"shape": list(value.shape), "dtype": str(value.dtype)}
    if isinstance(value, (np.integer, np.floating)):
        return value.item()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if re.search(r"(?i)(token|secret|password|api[_-]?key|authorization)", str(key)):
                out[str(key)] = "[REDACTED]"
            else:
                out[str(key)] = safe_json(item)
        return out
    if isinstance(value, (list, tuple, set)):
        return [safe_json(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def atomic_write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def ensure_rgb(image: np.ndarray) -> np.ndarray:
    if image.ndim == 2:
        return cv2.cvtColor(image, cv2.COLOR_GRAY2RGB)
    if image.shape[2] == 4:
        return cv2.cvtColor(image, cv2.COLOR_BGRA2RGB)
    if image.shape[2] == 3:
        # dxcam is configured as RGB; WGC adapter converts BGRA explicitly.
        return image
    raise ValueError(f"Unsupported image shape: {image.shape}")


def resize_max(image: np.ndarray, max_width: int) -> np.ndarray:
    height, width = image.shape[:2]
    if width <= max_width:
        return image
    scale = max_width / float(width)
    return cv2.resize(
        image,
        (max_width, max(1, int(round(height * scale)))),
        interpolation=cv2.INTER_AREA,
    )


def encode_jpeg(image: np.ndarray, max_width: int = 1600, quality: int = 82) -> bytes:
    image = ensure_rgb(image)
    image = resize_max(image, max_width)
    # OpenCV expects BGR when writing.
    bgr = cv2.cvtColor(image, cv2.COLOR_RGB2BGR)
    ok, buffer = cv2.imencode(".jpg", bgr, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
    if not ok:
        raise RuntimeError("JPEG encoding failed")
    return buffer.tobytes()


def decode_jpeg(data: bytes) -> np.ndarray:
    array = np.frombuffer(data, dtype=np.uint8)
    bgr = cv2.imdecode(array, cv2.IMREAD_COLOR)
    if bgr is None:
        raise ValueError("Invalid JPEG data")
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


def thumbnail_jpeg(image: np.ndarray, width: int = 360, quality: int = 70) -> bytes:
    thumb = resize_max(ensure_rgb(image), width)
    h, w = thumb.shape[:2]
    scale = min(1.0, width / float(w))
    if scale < 1.0:
        thumb = cv2.resize(thumb, (width, int(h * scale)), interpolation=cv2.INTER_AREA)
    return encode_jpeg(thumb, max_width=width, quality=quality)


def _gray_small(image: np.ndarray, size: tuple[int, int] = (64, 36)) -> np.ndarray:
    gray = cv2.cvtColor(ensure_rgb(image), cv2.COLOR_RGB2GRAY)
    return cv2.resize(gray, size, interpolation=cv2.INTER_AREA)


def mean_abs_diff(a: np.ndarray, b: np.ndarray) -> float:
    ga = _gray_small(a).astype(np.float32)
    gb = _gray_small(b).astype(np.float32)
    return float(np.mean(np.abs(ga - gb)) / 255.0)


def dhash64(image: np.ndarray) -> int:
    gray = cv2.cvtColor(ensure_rgb(image), cv2.COLOR_RGB2GRAY)
    small = cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA)
    diff = small[:, 1:] > small[:, :-1]
    value = 0
    for bit in diff.flatten():
        value = (value << 1) | int(bool(bit))
    return value


def hamming64(a: int, b: int) -> int:
    return int((a ^ b).bit_count())


def image_signature(image: np.ndarray) -> tuple[float, int]:
    """Return (change score 0..1, dhash) for a frame."""
    return mean_abs_diff(image, image), dhash64(image)


def normalize_angle(value: float) -> float:
    return value % (2 * math.pi)


async def maybe_await(value: Any) -> Any:
    if asyncio.iscoroutine(value) or hasattr(value, "__await__"):
        return await value
    return value


def run_async(coro: Any) -> Any:
    """Run a coroutine from a worker thread. Never call from the event loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    raise RuntimeError("run_async() cannot be called from a running event loop")


def strip_markdown_for_speech(text: str) -> str:
    # Solo se quitan los delimitadores de formato; el contenido (URLs, código,
    # palabras sueltas con asteriscos) se conserva tal cual.
    text = re.sub(r"```(?:[A-Za-z0-9_+-]+)?\s*(.*?)```", r"\1", text, flags=re.DOTALL)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\(([^)]*)\)", r"\1 (\2)", text)
    text = re.sub(r"^[ \t]*#{1,6}[ \t]*", "", text, flags=re.MULTILINE)
    text = re.sub(r"(\*\*|__)(.*?)\1", r"\2", text)
    text = re.sub(r"(\*|_)(.*?)\1", r"\2", text)
    text = re.sub(r"^[ \t]*>[ \t]?", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*[-•]\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"\s+", " ", text).strip()
    return text


_FILLER_SENTENCE = re.compile(
    r"^(claro|por supuesto|desde luego|entendido|de acuerdo|vale|aquí estoy|a sus órdenes)[,.\s]",
    re.IGNORECASE,
)


def speech_excerpt(
    text: str,
    *,
    max_chars: int = 600,
    max_sentences: int = 4,
) -> str:
    """Reduce una respuesta del modelo a algo que merezca la pena decir en voz alta.

    Conserva las primeras frases útiles y descarta encabezados, tablas y listas
    largas. El texto completo sigue disponible en la memoria y el dashboard.
    """
    prose: list[str] = []
    bullets: list[str] = []
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#") or line.startswith("|"):
            continue
        if set(line) <= set("-|: "):
            continue
        bullet = re.match(r"^[-*+]\s+(.*)", line)
        if bullet:
            bullets.append(bullet.group(1).strip())
        else:
            prose.append(line)
    cleaned = strip_markdown_for_speech("\n".join(prose or bullets))
    if not cleaned:
        return ""
    sentences = re.split(r"(?<=[.!?…])\s+", cleaned)
    picked: list[str] = []
    total = 0
    for sentence in sentences:
        sentence = sentence.strip()
        if not sentence:
            continue
        if len(picked) < max_sentences:
            if total + len(sentence) + 1 > max_chars:
                break
            if not picked and _FILLER_SENTENCE.match(sentence):
                continue
            picked.append(sentence)
            total += len(sentence) + 1
        else:
            break
    if not picked:
        picked = [cleaned[:max_chars].rstrip()]
    spoken = " ".join(picked).strip()
    return spoken


def split_sentences(text: str, max_chars: int = 280) -> list[str]:
    text = strip_markdown_for_speech(text)
    if not text:
        return []
    parts = re.split(r"(?<=[.!?…])\s+|\n+", text)
    chunks: list[str] = []
    current = ""
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if len(current) + len(part) + 1 <= max_chars:
            current = (current + " " + part).strip()
        else:
            if current:
                chunks.append(current)
            current = part
    if current:
        chunks.append(current)
    # Hard-wrap very long sentences.
    final: list[str] = []
    for chunk in chunks:
        while len(chunk) > max_chars:
            cut = chunk.rfind(" ", 0, max_chars)
            if cut < max_chars // 2:
                cut = max_chars
            final.append(chunk[:cut].strip())
            chunk = chunk[cut:].strip()
        if chunk:
            final.append(chunk)
    return final


def iter_chunks(data: bytes, size: int = 65536) -> Iterable[bytes]:
    for offset in range(0, len(data), size):
        yield data[offset : offset + size]


def probe_image_shape(data: bytes) -> tuple[int, int]:
    array = np.frombuffer(data, dtype=np.uint8)
    image = cv2.imdecode(array, cv2.IMREAD_COLOR)
    if image is None:
        return 0, 0
    return int(image.shape[1]), int(image.shape[0])
