from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Iterable

from jarvis.memory.extract import extract_profile_facts
from jarvis.util import truncate

_SECRET_PATTERNS = (
    re.compile(r"(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|secret|password|passwd|authorization)\b\s*[:=]\s*([^\s,;\"']{4,})"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{20,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{20,}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
)

_CAPITALIZED = re.compile(
    r"\b([A-ZÁÉÍÓÚÜÑ][a-záéíóúüñ]{2,}(?:\s+(?:de|del|la|el|los|las|y|of|the)?\s*[A-ZÁÉÍÓÚÜÑ][a-záéíóúüñ]{2,}){0,4})\b"
)
_CODE_IDENT = re.compile(r"\b(?:[A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_.]*|[a-z]+_[a-z0-9_]+|[A-Z][a-z0-9]+[A-Z][A-Za-z0-9]*)\b")
_PATH = re.compile(r"(?:[A-Za-z]:\\[^\s\"'<>|{}]+|(?:\.{0,2}/)[^\s\"'<>|{}()\[\]]+)")
_URL = re.compile(r"https?://[^\s<>\"')]+")
_DATE = re.compile(r"\b(?:\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2})\b")
_QUOTED = re.compile(r"[\"“”']([^\"“”'\n]{3,80})[\"“”']")
_HASHTAG = re.compile(r"(?<!\w)#([A-Za-zÁÉÍÓÚÜÑáéíóúüñ0-9_]{2,40})")
_MENTION = re.compile(r"(?<!\w)@([A-Za-z0-9_]{2,40})")

_STOPWORDS = {
    "el", "la", "los", "las", "un", "una", "unos", "unas", "de", "del", "al",
    "y", "o", "en", "por", "para", "con", "sin", "que", "como", "este", "esta",
    "esto", "estos", "estas", "hoy", "ayer", "mañana", "si", "no", "pero",
    "the", "and", "for", "with", "this", "that", "from", "user", "system",
}

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?…])\s+|\n+")
_HEADING = re.compile(r"(?m)^(#{1,6})[ \t]+(.{2,120})$")


def headings(text: str) -> list[tuple[int, str]]:
    """Encabezados Markdown con su posición; sirve para titular fragmentos."""
    return [(match.start(), match.group(2).strip()) for match in _HEADING.finditer(str(text or ""))]


def heading_at(items: list[tuple[int, str]], position: int) -> str:
    """Último encabezado anterior a ``position`` (sección que contiene el texto)."""
    current = ""
    for start, title in items:
        if start > position:
            break
        current = title
    return current


def snippet(text: str, terms: list[str], *, width: int = 260) -> str:
    """Ventana de texto centrada en los términos de la consulta.

    Evita enviar al modelo la primera frase de una sección cuando lo relevante
    está unas líneas más abajo. Si no hay coincidencia, devuelve el inicio.
    """
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if not clean:
        return ""
    width = max(80, int(width))
    lowered = clean.casefold()
    best_pos = -1
    best_hits = 0
    for term in dict.fromkeys(term.casefold() for term in terms if term):
        start = 0
        for _ in range(20):
            pos = lowered.find(term, start)
            if pos < 0:
                break
            window = lowered[max(0, pos - width // 3) : pos + width]
            hits = sum(1 for item in terms if item.casefold() in window)
            if hits > best_hits:
                best_hits = hits
                best_pos = pos
            start = pos + len(term)
            if start >= len(lowered):
                break
    if best_pos < 0:
        return truncate(clean, width)
    start = max(0, best_pos - width // 3)
    end = min(len(clean), start + width)
    if start > 0:
        space = clean.find(" ", start, best_pos if best_pos > start else end)
        if space >= 0:
            start = space + 1
    if end < len(clean):
        space = clean.rfind(" ", start, end)
        if space > start:
            end = space
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(clean) else ""
    return f"{prefix}{clean[start:end].strip()}{suffix}"


def normalize(text: str) -> str:
    value = unicodedata.normalize("NFKD", str(text or "").casefold())
    value = "".join(char for char in value if not unicodedata.combining(char))
    value = re.sub(r"[^\w\s]+", " ", value, flags=re.UNICODE)
    return re.sub(r"\s+", " ", value).strip()


def tokenize(text: str) -> list[str]:
    return [token for token in re.findall(r"[\wáéíóúüñ]+", normalize(text), re.UNICODE) if len(token) > 1]


def query_tokens(text: str, *, limit: int = 16) -> list[str]:
    """Tokens útiles para una consulta: sin stopwords y sin repetidos.

    Si la consulta solo contiene stopwords se conservan para no dejarla vacía.
    """
    tokens = tokenize(text)
    filtered = [token for token in tokens if token not in _STOPWORDS]
    if filtered:
        tokens = filtered
    unique: list[str] = []
    seen: set[str] = set()
    for token in tokens:
        if token not in seen:
            seen.add(token)
            unique.append(token)
    return unique[: max(1, int(limit))]


def content_hash(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8", errors="replace")).hexdigest()


def redact_secrets(text: str) -> tuple[str, bool]:
    """Remove credentials while preserving the rest of the content."""
    value = str(text or "")
    redacted = False
    for pattern in _SECRET_PATTERNS:
        def _replace(match: re.Match[str]) -> str:
            nonlocal redacted
            redacted = True
            if match.lastindex and match.lastindex >= 2:
                return f"{match.group(1)}=[REDACTED]"
            return "[REDACTED]"
        value = pattern.sub(_replace, value)
    return value, redacted


def summarize(text: str, limit: int = 260) -> str:
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if not clean:
        return ""
    first = _SENTENCE_SPLIT.split(clean, maxsplit=1)[0].strip()
    return truncate(first or clean, limit)


@dataclass(slots=True)
class TextChunk:
    text: str
    index: int
    start: int
    end: int


def chunk_text(text: str, *, max_chars: int = 1200, overlap: int = 150) -> list[TextChunk]:
    """Paragraph-aware chunking with a small overlap, deterministic and cheap."""
    source = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not source:
        return []
    max_chars = max(200, int(max_chars))
    overlap = max(0, min(int(overlap), max_chars // 3))
    paragraphs = [part.strip() for part in re.split(r"\n{2,}", source) if part.strip()]
    chunks: list[TextChunk] = []
    current = ""
    start = 0
    cursor = 0
    for paragraph in paragraphs:
        piece = paragraph if not current else "\n\n" + paragraph
        if len(current) + len(piece) <= max_chars:
            if not current:
                start = max(0, source.find(paragraph, cursor))
            current += piece
            cursor = source.find(paragraph, cursor) + len(paragraph)
            continue
        if current:
            chunks.append(TextChunk(current, len(chunks), start, start + len(current)))
            tail = ""
            if overlap:
                tail = current[-overlap:]
                # No empezar el siguiente fragmento a mitad de palabra.
                cut = tail.find(" ")
                tail = tail[cut + 1 :] if 0 <= cut < len(tail) - 1 else ""
            current = (tail + "\n\n" + paragraph).strip() if tail else paragraph
            start = max(0, source.find(paragraph, cursor))
        else:
            current = paragraph
            start = max(0, source.find(paragraph, cursor))
        cursor = source.find(paragraph, cursor) + len(paragraph)
        while len(current) > max_chars:
            cut = current.rfind(" ", 0, max_chars)
            if cut < max_chars // 2:
                cut = max_chars
            chunks.append(TextChunk(current[:cut].strip(), len(chunks), start, start + cut))
            start += cut
            current = current[cut:].strip()
    if current:
        chunks.append(TextChunk(current, len(chunks), start, start + len(current)))
    return chunks


def extract_entities(text: str, *, limit: int = 48) -> list[dict[str, Any]]:
    """Rule-based entity extraction. No remote model and no code execution."""
    value = str(text or "")
    found: dict[tuple[str, str], dict[str, Any]] = {}

    def add(name: str, kind: str, position: int) -> None:
        cleaned = re.sub(r"\s+", " ", name).strip(" .,;:!?()[]{}<>\"'")
        if not cleaned or len(cleaned) < 2 or len(cleaned) > 90:
            return
        if normalize(cleaned) in _STOPWORDS:
            return
        key = (normalize(cleaned), kind)
        entry = found.get(key)
        if entry is None:
            found[key] = {"name": cleaned, "kind": kind, "count": 1, "first": position}
        else:
            entry["count"] += 1
            entry["first"] = min(int(entry["first"]), position)

    for pattern, kind in (
        (_PATH, "file"),
        (_URL, "url"),
        (_DATE, "date"),
        (_CODE_IDENT, "code"),
        (_HASHTAG, "tag"),
        (_MENTION, "person"),
        (_QUOTED, "concept"),
    ):
        for match in pattern.finditer(value):
            add(match.group(1) if pattern.groups else match.group(0), kind, match.start())

    for match in _CAPITALIZED.finditer(value):
        phrase = match.group(1).strip()
        if phrase.casefold() in _STOPWORDS:
            continue
        add(phrase, "entity", match.start())

    items = sorted(
        found.values(),
        key=lambda item: (-int(item["count"]), int(item["first"]), str(item["name"]).casefold()),
    )
    return items[: max(1, int(limit))]


def cooccurrence_edges(entities: Iterable[dict[str, Any]], *, limit: int = 40) -> list[tuple[str, str, str, float]]:
    names = [str(item.get("name") or "") for item in entities if item.get("name")]
    unique: list[str] = []
    seen: set[str] = set()
    for name in names:
        key = normalize(name)
        if key and key not in seen:
            seen.add(key)
            unique.append(name)
    edges: list[tuple[str, str, str, float]] = []
    for index, left in enumerate(unique[:20]):
        for right in unique[index + 1 : index + 8]:
            edges.append((left, right, "RELATED_TO", 0.55))
            if len(edges) >= limit:
                return edges
    return edges


def classify(text: str, *, default: str = "episode") -> str:
    value = normalize(text)
    if re.search(r"\b(decid|decision|elegimos|escogimos|acordamos)\b", value):
        return "decision"
    if re.search(r"\b(solucion|arregl|repar|fix|resuelt|workaround)\b", value):
        return "solution"
    if re.search(r"\b(procedimiento|paso a paso|tutorial|como hacer|workflow|flujo)\b", value):
        return "procedural"
    return default


def profile_facts(text: str) -> list[dict[str, Any]]:
    try:
        return extract_profile_facts(text)
    except Exception:
        return []


def make_title(text: str, *, fallback: str = "Recuerdo") -> str:
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if not clean:
        return fallback
    first = _SENTENCE_SPLIT.split(clean, maxsplit=1)[0].strip()
    return truncate(first or clean, 110)
