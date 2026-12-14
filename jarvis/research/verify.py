"""Evidence verification for research reports.

A finding is a claim plus the page it came from and the exact words that
support it. The quote is checked in code against the saved page text, not by
asking a model whether it agrees. Citations are renumbered by the engine; a
number that points nowhere becomes ``[?]``.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Iterable

from ..util import truncate

_TOKEN_RE = re.compile(r"[\wáéíóúüñ]+", re.UNICODE)
_CITATION_RE = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")


def normalize(text: str) -> str:
    value = unicodedata.normalize("NFKD", str(text or "")).casefold()
    value = "".join(char for char in value if not unicodedata.combining(char))
    value = re.sub(r"[^\w\s]+", " ", value, flags=re.UNICODE)
    return re.sub(r"\s+", " ", value).strip()


def _tokens(text: str) -> set[str]:
    return {token for token in _TOKEN_RE.findall(normalize(text)) if len(token) > 2}


def quote_support(quote: str, page: str) -> str:
    """Return ``exact``, ``partial`` or ``missing``.

    Exact means the normalized quote is a substring of the normalized page.
    Partial means at least 85% of the quote tokens appear in the page and the
    quote is long enough to be evidence. Missing means it cannot support a
    claim.
    """
    quote_n = normalize(quote)
    page_n = normalize(page)
    if not quote_n or not page_n:
        return "missing"
    if quote_n in page_n:
        return "exact"
    quote_tokens = _tokens(quote)
    if len(quote_tokens) < 4:
        return "missing"
    page_tokens = _tokens(page)
    if not page_tokens:
        return "missing"
    overlap = len(quote_tokens & page_tokens) / len(quote_tokens)
    return "partial" if overlap >= 0.85 else "missing"


def extract_quote(page: str, query: str, *, max_chars: int = 420) -> str:
    """Pick the sentence that best matches the query, deterministically."""
    text = re.sub(r"\s+", " ", page or "").strip()
    if not text:
        return ""
    sentences = re.split(r"(?<=[.!?])\s+", text)
    query_tokens = _tokens(query)
    best = ""
    best_score = -1.0
    for sentence in sentences:
        sentence = sentence.strip()
        if len(sentence) < 40:
            continue
        tokens = _tokens(sentence)
        if not tokens:
            continue
        overlap = len(tokens & query_tokens) / max(1, len(query_tokens))
        length_bonus = min(len(sentence), 240) / 1000.0
        score = overlap + length_bonus
        if score > best_score:
            best = sentence
            best_score = score
    if not best:
        best = text
    return truncate(best, max_chars)


def fix_citations(body: str, valid: Iterable[int]) -> str:
    valid_set = {int(item) for item in valid}

    def replace(match: re.Match[str]) -> str:
        numbers = [int(item.strip()) for item in match.group(1).split(",")]
        kept = [str(number) for number in numbers if number in valid_set]
        return f"[{','.join(kept)}]" if kept else "[?]"

    return _CITATION_RE.sub(replace, body or "")


@dataclass(slots=True)
class Finding:
    claim: str
    source_url: str
    quote: str
    support: str = "missing"
    source_title: str = ""
    subquestion: str = ""
    number: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "number": self.number,
            "claim": self.claim,
            "source_url": self.source_url,
            "source_title": self.source_title,
            "quote": self.quote,
            "support": self.support,
            "subquestion": self.subquestion,
        }


@dataclass(slots=True)
class ResearchReport:
    question: str
    report: str
    findings: list[Finding] = field(default_factory=list)
    sources: list[dict[str, str]] = field(default_factory=list)
    verified: int = 0
    created_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "question": self.question,
            "report": self.report,
            "findings": [finding.to_dict() for finding in self.findings],
            "sources": self.sources,
            "verified": self.verified,
            "total_findings": len(self.findings),
            "created_at": self.created_at,
        }


SUPPORT_LABEL = {
    "exact": "cita verificada",
    "partial": "cita parcial",
    "missing": "cita no encontrada",
    "unread": "página no leída",
}


def render_report(question: str, findings: list[Finding]) -> str:
    if not findings:
        return (
            f"# {question}\n\n"
            "No se encontraron fuentes verificables. No se afirma nada sin evidencia."
        )
    lines = [f"# {question}", "", "## Hallazgos", ""]
    for finding in findings:
        label = SUPPORT_LABEL.get(finding.support, finding.support)
        lines.append(f"### [{finding.number}] {truncate(finding.claim, 180)}")
        lines.append("")
        lines.append(f"- Fuente: {finding.source_url}")
        if finding.quote:
            lines.append(f'- Cita: "{truncate(finding.quote, 360)}"')
        lines.append(f"- Verificación: {label}")
        lines.append("")
    lines.append("## Fuentes")
    lines.append("")
    seen: set[str] = set()
    for finding in findings:
        if finding.source_url in seen:
            continue
        seen.add(finding.source_url)
        lines.append(f"{finding.number}. {finding.source_title or finding.source_url} — {finding.source_url}")
    exact = sum(1 for finding in findings if finding.support == "exact")
    partial = sum(1 for finding in findings if finding.support == "partial")
    missing = sum(1 for finding in findings if finding.support == "missing")
    lines.extend(
        [
            "",
            "## Verificación",
            "",
            f"- Citas exactas: {exact}",
            f"- Citas parciales: {partial}",
            f"- Citas no encontradas: {missing}",
            f"- Total de hallazgos: {len(findings)}",
        ]
    )
    return "\n".join(lines)
