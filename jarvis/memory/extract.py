"""Conservative profile extraction from explicit first-person statements.

This is deliberately rule-based and narrow: it only stores what the user says
about themselves, never what a question, a quotation or a third party says.
The model can still call ``remember_fact`` for anything else.
"""

from __future__ import annotations

import re
from typing import Any

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bme llamo\s+([\wÁÉÍÓÚÜÑáéíóúüñ][\wÁÉÍÓÚÜÑáéíóúüñ .'\-]{1,40})", re.I), "name"),
    (re.compile(r"\bmi nombre es\s+([\wÁÉÍÓÚÜÑáéíóúüñ][\wÁÉÍÓÚÜÑáéíóúüñ .'\-]{1,40})", re.I), "name"),
    (re.compile(r"\bvivo en\s+([\wÁÉÍÓÚÜÑáéíóúüñ][\wÁÉÍÓÚÜÑáéíóúüñ .'\-]{1,60})", re.I), "city"),
    (re.compile(r"\bsoy de\s+([\wÁÉÍÓÚÜÑáéíóúüñ][\wÁÉÍÓÚÜÑáéíóúüñ .'\-]{1,60})", re.I), "city"),
    (re.compile(r"\btrabajo (?:como|de)\s+([\wÁÉÍÓÚÜÑáéíóúüñ][\wÁÉÍÓÚÜÑáéíóúüñ .'\-]{1,60})", re.I), "job"),
    (re.compile(r"\bmi cumpleaños es\s+([\wÁÉÍÓÚÜÑáéíóúüñ][\wÁÉÍÓÚÜÑáéíóúüñ .,'\-]{1,40})", re.I), "birthday"),
    (re.compile(r"\bprefiero\s+([\wÁÉÍÓÚÜÑáéíóúüñ][\wÁÉÍÓÚÜÑáéíóúüñ .,'\-]{1,90})", re.I), "preference"),
    (re.compile(r"\bestoy (?:trabajando en|desarrollando|creando)\s+([\wÁÉÍÓÚÜÑáéíóúüñ][\wÁÉÍÓÚÜÑáéíóúüñ .,'\-]{1,80})", re.I), "project"),
)

_TRIM = " .,;:!?¡¿\n\t"


def _clean(value: str) -> str:
    value = re.split(r"[.!?¡¿]\s", value, maxsplit=1)[0]
    return value.strip(_TRIM)[:120]


def extract_profile_facts(text: str) -> list[dict[str, Any]]:
    raw = (text or "").strip()
    if not raw or raw.startswith(("¿", "?")) or "?" in raw[:40]:
        return []
    if re.search(r"\b(mi amigo|mi amiga|dice que|según|creo que|pienso que)\b", raw, re.I):
        return []
    found: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for pattern, key in _PATTERNS:
        for match in pattern.finditer(raw):
            value = _clean(match.group(1))
            if not value or len(value) < 2:
                continue
            marker = (key, value.casefold())
            if marker in seen:
                continue
            seen.add(marker)
            found.append(
                {
                    "key": key,
                    "value": value,
                    "confidence": 0.7,
                    "source": "voice",
                    "importance": 0.6 if key in {"name", "city", "job"} else 0.5,
                }
            )
    return found


def remember_profile_facts(memory: Any, text: str, *, scope: str = "user") -> list[dict[str, Any]]:
    stored: list[dict[str, Any]] = []
    for fact in extract_profile_facts(text):
        try:
            stored.append(
                memory.remember(
                    scope=scope,
                    key=fact["key"],
                    value=fact["value"],
                    confidence=fact["confidence"],
                    importance=fact["importance"],
                    source=fact["source"],
                )
            )
        except Exception:
            continue
    return stored
