from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import dataclass, field
from typing import Any

import cv2
import numpy as np




@dataclass(slots=True)
class OCRLine:
    text: str
    x: int
    y: int
    width: int
    height: int

    def to_dict(self) -> dict[str, Any]:
        return {"text": self.text, "x": self.x, "y": self.y, "width": self.width, "height": self.height}


@dataclass(slots=True)
class OCRResult:
    text: str
    language: str = ""
    engine: str = "windows-media-ocr"
    duration_ms: float = 0.0
    lines: list[OCRLine] = field(default_factory=list)
    error: str = ""
    available: bool = True

    def to_dict(self, include_lines: bool = True) -> dict[str, Any]:
        value = {
            "text": self.text,
            "language": self.language,
            "engine": self.engine,
            "duration_ms": round(self.duration_ms, 1),
            "error": self.error,
            "available": self.available,
        }
        if include_lines:
            value["lines"] = [line.to_dict() for line in self.lines[:80]]
        return value


_engine_lock = threading.Lock()
_engines: dict[str, Any] = {}


def _get_engine(preferred_languages: list[str]) -> Any:
    from winrt.windows.globalization import Language
    from winrt.windows.media.ocr import OcrEngine

    available = {lang.language_tag: lang for lang in OcrEngine.available_recognizer_languages}
    candidates = [lang for lang in preferred_languages if lang in available]
    candidates += [lang for lang in ("es-ES", "es-MX", "en-US") if lang in available]
    candidates += list(available.keys())
    key = ",".join(candidates[:3])
    with _engine_lock:
        if key in _engines:
            return _engines[key]
        engine = None
        for tag in candidates:
            try:
                engine = OcrEngine.try_create_from_language(Language(tag))
                if engine is not None:
                    break
            except Exception:
                continue
        if engine is None:
            try:
                engine = OcrEngine.try_create_from_user_profile_languages()
            except Exception:
                engine = None
        _engines[key] = engine
        return engine


async def _recognize(image: np.ndarray, preferred_languages: list[str]) -> OCRResult:
    from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.storage.streams import DataWriter

    engine = _get_engine(preferred_languages)
    if engine is None:
        return OCRResult(
            text="",
            engine="windows-media-ocr",
            available=False,
            error="Windows OCR no tiene ningún idioma instalado",
        )
    if image.ndim == 2:
        bgra = cv2.cvtColor(image, cv2.COLOR_GRAY2BGRA)
    elif image.shape[2] == 3:
        bgra = cv2.cvtColor(image, cv2.COLOR_RGB2BGRA)
    elif image.shape[2] == 4:
        bgra = image
    else:
        raise ValueError(f"Unsupported image shape for OCR: {image.shape}")
    bgra = np.ascontiguousarray(bgra, dtype=np.uint8)
    height, width = bgra.shape[:2]
    writer = DataWriter()
    writer.write_bytes(bgra.tobytes())
    buffer = writer.detach_buffer()
    bitmap = SoftwareBitmap.create_copy_from_buffer(
        buffer, BitmapPixelFormat.BGRA8, width, height, BitmapAlphaMode.IGNORE
    )
    started = time.perf_counter()
    result = await engine.recognize_async(bitmap)
    elapsed = (time.perf_counter() - started) * 1000
    lines: list[OCRLine] = []
    for line in result.lines:
        words = list(line.words)
        if not words:
            continue
        x = min(int(word.bounding_rect.x) for word in words)
        y = min(int(word.bounding_rect.y) for word in words)
        right = max(int(word.bounding_rect.x + word.bounding_rect.width) for word in words)
        bottom = max(int(word.bounding_rect.y + word.bounding_rect.height) for word in words)
        lines.append(
            OCRLine(
                text=line.text,
                x=x,
                y=y,
                width=max(1, right - x),
                height=max(1, bottom - y),
            )
        )
    text = "\n".join(line.text for line in lines).strip() or (result.text or "").strip()
    try:
        language = engine.recognizer_language.language_tag
    except Exception:
        language = ""
    return OCRResult(
        text=text,
        language=language,
        duration_ms=elapsed,
        lines=lines,
    )


def ocr_image(
    image: np.ndarray,
    *,
    preferred_languages: list[str] | None = None,
    max_width: int = 1600,
) -> OCRResult:
    """Synchronous Windows Media OCR, intended for worker threads."""
    from ..util import resize_max

    if image is None or image.size == 0:
        return OCRResult(text="", available=False, error="empty image")
    work = resize_max(image, max_width=max(200, max_width))
    languages = preferred_languages or ["es-ES", "es-MX", "en-US"]
    try:
        return asyncio.run(_recognize(work, languages))
    except Exception as exc:
        return OCRResult(
            text="",
            available=False,
            error=f"{type(exc).__name__}: {exc}",
        )
