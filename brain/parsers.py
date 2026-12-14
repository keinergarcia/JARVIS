from __future__ import annotations

import html
import re
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

TEXT_SUFFIXES = {
    ".txt", ".md", ".markdown", ".rst", ".log", ".csv", ".tsv", ".json",
    ".jsonl", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".xml",
    ".html", ".htm", ".css", ".scss", ".js", ".jsx", ".ts", ".tsx", ".py",
    ".ps1", ".bat", ".cmd", ".sh", ".sql", ".java", ".cs", ".cpp", ".c",
    ".h", ".hpp", ".go", ".rs", ".rb", ".php", ".vue", ".svelte", ".lua",
}
PDF_SUFFIXES = {".pdf"}
DOCX_SUFFIXES = {".docx"}
SKIP_SUFFIXES = {".bin", ".exe", ".dll", ".onnx", ".pt", ".pth", ".gguf", ".safetensors", ".mp4", ".mp3", ".wav", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".zip", ".7z", ".rar"}


@dataclass(slots=True)
class ParsedDocument:
    text: str
    kind: str
    method: str
    error: str = ""
    warning: str = ""

    @property
    def ok(self) -> bool:
        return bool(self.text.strip()) and not self.error


def _decode(data: bytes) -> str:
    for encoding in ("utf-8", "utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _html_text(value: str) -> str:
    value = re.sub(r"(?is)<(script|style).*?</\1>", " ", value)
    value = re.sub(r"(?is)<br\s*/?>|</p>|</div>|</li>|</h[1-6]>", "\n", value)
    value = re.sub(r"(?is)<[^>]+>", " ", value)
    return re.sub(r"[ \t]+", " ", html.unescape(value)).strip()


def _pdf_unescape(value: str) -> str:
    value = re.sub(r"\\([nrtbf()\\])", lambda match: {"n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f"}.get(match.group(1), match.group(1)), value)
    value = re.sub(r"\\([0-7]{1,3})", lambda match: chr(int(match.group(1), 8)), value)
    return value


def _basic_pdf_text(data: bytes) -> str:
    """Best-effort text extraction for uncompressed/Flate PDFs.

    This is intentionally a fallback. It does not execute PDF actions and it
    declares failure when the document is image-only or uses unsupported
    encoding. If ``pypdf`` is installed, that parser is preferred.
    """
    pieces: list[str] = []
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, re.S):
        raw = match.group(1)
        if b"FlateDecode" in data[max(0, match.start() - 300) : match.start()]:
            try:
                raw = zlib.decompress(raw)
            except zlib.error:
                continue
        text = raw.decode("latin-1", errors="ignore")
        for token in re.finditer(r"\((?:[^()\\]|\\.)*\)\s*Tj|\[(?:[^\[\]]*)\]\s*TJ", text, re.S):
            snippet = token.group(0)
            strings = re.findall(r"\((?:[^()\\]|\\.)*\)", snippet)
            if strings:
                pieces.append(" ".join(_pdf_unescape(item[1:-1]) for item in strings))
    return re.sub(r"[ \t]+", " ", "\n".join(pieces)).strip()


def _pdf_text(path: Path, data: bytes) -> ParsedDocument:
    try:
        from pypdf import PdfReader  # type: ignore

        reader = PdfReader(str(path))
        text = "\n\n".join((page.extract_text() or "") for page in reader.pages).strip()
        return ParsedDocument(text=text, kind="pdf", method="pypdf")
    except ImportError:
        pass
    except Exception as exc:
        return ParsedDocument(text="", kind="pdf", method="pypdf", error=f"{type(exc).__name__}: {exc}")
    text = _basic_pdf_text(data)
    if not text:
        return ParsedDocument(
            text="",
            kind="pdf",
            method="basic",
            error="PDF sin texto extraíble (posible PDF escaneado o con codificación no soportada)",
            warning="Instala pypdf para una extracción más completa; no se ha descargado nada.",
        )
    return ParsedDocument(
        text=text,
        kind="pdf",
        method="basic",
        warning="Extracción PDF básica; puede omitir parte del texto.",
    )


def _docx_text(data: bytes) -> ParsedDocument:
    try:
        with zipfile.ZipFile(__import__("io").BytesIO(data)) as archive:
            xml = archive.read("word/document.xml").decode("utf-8", errors="replace")
        text = re.sub(r"</w:p>", "\n", xml)
        text = re.sub(r"<[^>]+>", "", text)
        return ParsedDocument(text=html.unescape(text).strip(), kind="docx", method="docx-xml")
    except Exception as exc:
        return ParsedDocument(text="", kind="docx", method="docx-xml", error=f"{type(exc).__name__}: {exc}")


def parse_file(path: Path, *, max_bytes: int = 4_000_000) -> ParsedDocument:
    try:
        stat = path.stat()
    except OSError as exc:
        return ParsedDocument(text="", kind="file", method="none", error=str(exc))
    if stat.st_size > max_bytes:
        return ParsedDocument(text="", kind="file", method="none", error=f"Archivo demasiado grande: {stat.st_size} bytes")
    suffix = path.suffix.lower()
    if suffix in SKIP_SUFFIXES:
        return ParsedDocument(text="", kind="binary", method="none", error="Tipo binario excluido")
    try:
        data = path.read_bytes()
    except OSError as exc:
        return ParsedDocument(text="", kind="file", method="none", error=str(exc))
    if suffix in PDF_SUFFIXES:
        return _pdf_text(path, data)
    if suffix in DOCX_SUFFIXES:
        return _docx_text(data)
    if suffix in {".html", ".htm"}:
        return ParsedDocument(text=_html_text(_decode(data)), kind="html", method="html-text")
    if suffix not in TEXT_SUFFIXES and b"\x00" in data[:4096]:
        return ParsedDocument(text="", kind="binary", method="none", error="Contenido binario sin parser")
    text = _decode(data)
    if "\x00" in text[:4096]:
        return ParsedDocument(text="", kind="binary", method="none", error="Contenido binario sin parser")
    kind = "markdown" if suffix in {".md", ".markdown"} else "code" if suffix in {".py", ".js", ".ts", ".tsx", ".jsx", ".css", ".html", ".ps1", ".sh", ".sql"} else "text"
    return ParsedDocument(text=text, kind=kind, method="text")


def iter_source_files(root: Path, excludes: list[str], *, max_files: int = 2000) -> list[Path]:
    root = root.resolve()
    if root.is_file():
        return [root] if root.exists() else []
    files: list[Path] = []
    excluded = [item.casefold() for item in excludes if item]
    for path in root.rglob("*"):
        if len(files) >= max_files:
            break
        try:
            if not path.is_file():
                continue
            parts = {part.casefold() for part in path.parts}
            if any(part in parts for part in excluded):
                continue
            suffix = path.suffix.lower()
            if suffix in SKIP_SUFFIXES:
                continue
            if suffix and suffix not in TEXT_SUFFIXES | PDF_SUFFIXES | DOCX_SUFFIXES:
                continue
            files.append(path)
        except OSError:
            continue
    return files


def source_allowed(path: Path, roots: list[Path]) -> bool:
    try:
        resolved = path.resolve()
    except OSError:
        return False
    for root in roots:
        try:
            resolved.relative_to(root.resolve())
            return True
        except ValueError:
            continue
    return False
