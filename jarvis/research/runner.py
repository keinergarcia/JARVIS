"""Deep research pipeline with deterministic evidence checks.

Stages: PLAN -> INVESTIGATE -> WRITE -> VERIFY. The runner never trusts a
snippet: it opens the page, extracts a quote, and checks that quote against the
saved text. A report is assembled from verified findings, not from free-form
model prose, so every citation has a source behind it.

Search and fetch are injectable, which keeps the pipeline testable offline and
lets the caller choose a different provider.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from ..config import DATA_DIR, ensure_dirs
from ..util import new_id, truncate
from .verify import (
    Finding,
    ResearchReport,
    extract_quote,
    fix_citations,
    quote_support,
    render_report,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS research_reports (
    id TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    question TEXT NOT NULL,
    report TEXT NOT NULL,
    findings TEXT NOT NULL DEFAULT '[]',
    sources TEXT NOT NULL DEFAULT '[]',
    verified INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_research_ts ON research_reports(ts DESC);
"""


@dataclass(slots=True)
class SearchHit:
    title: str
    url: str
    snippet: str = ""

    def to_dict(self) -> dict[str, str]:
        return {"title": self.title, "url": self.url, "snippet": self.snippet}


class DuckDuckGoSearch:
    """Minimal key-free HTML search; returns [] on any failure."""

    def __init__(self, timeout: float = 20.0) -> None:
        self.timeout = timeout

    def __call__(self, query: str, limit: int = 5) -> list[SearchHit]:
        try:
            return self.search(query, limit)
        except Exception:
            return []

    def search(self, query: str, limit: int = 5) -> list[SearchHit]:
        import httpx

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) JARVIS/0.1",
            "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
        }
        with httpx.Client(
            timeout=httpx.Timeout(self.timeout, connect=6.0),
            follow_redirects=True,
            headers=headers,
        ) as client:
            response = client.post(
                "https://html.duckduckgo.com/html/",
                data={"q": query, "kl": "es-es"},
            )
            response.raise_for_status()
            html = response.text

        hits: list[SearchHit] = []
        pattern = re.compile(
            r'<a[^>]+class="[^"]*result__a[^"]*"[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
            re.IGNORECASE | re.DOTALL,
        )
        for match in pattern.finditer(html):
            url = _unwrap_ddg(match.group(1))
            title = re.sub(r"<[^>]+>", "", match.group(2))
            title = re.sub(r"\s+", " ", title).strip()
            if not url.startswith("http") or not title:
                continue
            hits.append(SearchHit(title=title, url=url))
            if len(hits) >= max(1, min(limit, 10)):
                break
        return hits


def _unwrap_ddg(url: str) -> str:
    if url.startswith("//"):
        url = "https:" + url
    parsed = urllib.parse.urlsplit(url)
    if "duckduckgo.com" in parsed.netloc and parsed.path.startswith("/l/"):
        query = urllib.parse.parse_qs(parsed.query)
        target = query.get("uddg", [""])[0]
        if target:
            return urllib.parse.unquote(target)
    return url


class ResearchRunner:
    def __init__(
        self,
        *,
        store_path: Path | str | None = None,
        search: Callable[..., Any] | None = None,
        fetch: Callable[[str], Any] | None = None,
        brain: Callable[[str], str] | None = None,
        max_sources: int = 6,
        max_seconds: float = 180.0,
        fetch_chars: int = 30_000,
        bus: Any | None = None,
    ) -> None:
        ensure_dirs()
        self.path = Path(store_path) if store_path else DATA_DIR / "jarvis.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=20)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()
        self.search = search or DuckDuckGoSearch()
        self.fetch = fetch or _default_fetch
        self.brain = brain
        self.max_sources = max(1, int(max_sources))
        self.max_seconds = max(10.0, float(max_seconds))
        self.fetch_chars = max(2000, int(fetch_chars))
        self.bus = bus

    def _publish(self, type_: str, summary: str, data: dict[str, Any]) -> None:
        if self.bus is None:
            return
        try:
            from ..events import Event

            self.bus.publish(Event(type=type_, summary=summary, data=data))
        except Exception:
            pass

    # ------------------------------------------------------------------ planning
    def _plan(self, question: str) -> list[str]:
        if self.brain is None:
            return [question]
        prompt = (
            "Divide esta pregunta de investigación en 2-4 subpreguntas concretas. "
            "Devuelve SOLO un array JSON de strings, sin markdown.\n\n"
            f"Pregunta: {question}"
        )
        try:
            raw = self.brain(prompt) or ""
            start, end = raw.find("["), raw.rfind("]")
            if start >= 0 and end > start:
                items = json.loads(raw[start : end + 1])
                result = [str(item).strip() for item in items if str(item).strip()]
                if result:
                    return result[:4]
        except Exception:
            pass
        return [question]

    # ------------------------------------------------------------------ research
    def run(self, question: str) -> dict[str, Any]:
        question = (question or "").strip()
        if not question:
            raise ValueError("La pregunta de investigación está vacía")
        started = time.time()
        subquestions = self._plan(question)
        findings: list[Finding] = []
        sources: list[dict[str, str]] = []
        seen_urls: set[str] = set()

        for subquestion in subquestions:
            if len(findings) >= self.max_sources or time.time() - started >= self.max_seconds:
                break
            hits = self._search(subquestion)
            for hit in hits:
                if len(findings) >= self.max_sources or time.time() - started >= self.max_seconds:
                    break
                if hit.url in seen_urls:
                    continue
                seen_urls.add(hit.url)
                page = self._fetch(hit.url)
                if not page:
                    continue
                quote = extract_quote(page, subquestion)
                support = quote_support(quote, page)
                findings.append(
                    Finding(
                        claim=truncate(hit.title or quote, 220),
                        source_url=hit.url,
                        source_title=hit.title,
                        quote=quote,
                        support=support,
                        subquestion=subquestion,
                        number=len(findings) + 1,
                    )
                )
                sources.append({"title": hit.title, "url": hit.url})

        report_body = render_report(question, findings)
        report_body = fix_citations(report_body, {finding.number for finding in findings})
        verified = sum(1 for finding in findings if finding.support in {"exact", "partial"})
        report = ResearchReport(
            question=question,
            report=report_body,
            findings=findings,
            sources=sources,
            verified=verified,
            created_at=time.time(),
        )
        report_id = self._save(report)
        payload = report.to_dict()
        payload["id"] = report_id
        self._publish(
            "research.completed",
            f"Investigación completada: {truncate(question, 80)}",
            {
                "id": report_id,
                "question": question,
                "verified": verified,
                "findings": len(findings),
            },
        )
        return payload

    def _search(self, query: str) -> list[SearchHit]:
        try:
            try:
                raw = self.search(query, limit=4)
            except TypeError:
                raw = self.search(query)
        except Exception:
            return []
        hits: list[SearchHit] = []
        for item in raw or []:
            if isinstance(item, SearchHit):
                hits.append(item)
            elif isinstance(item, dict):
                url = str(item.get("url") or item.get("href") or "")
                if url.startswith("http"):
                    hits.append(
                        SearchHit(
                            title=str(item.get("title") or url),
                            url=url,
                            snippet=str(item.get("snippet") or item.get("body") or ""),
                        )
                    )
            elif isinstance(item, (tuple, list)) and len(item) >= 2:
                url = str(item[1])
                if url.startswith("http"):
                    hits.append(SearchHit(title=str(item[0]), url=url))
        return hits

    def _fetch(self, url: str) -> str:
        try:
            value = self.fetch(url)
        except Exception:
            return ""
        if isinstance(value, dict):
            text = value.get("text") or value.get("content") or ""
            return str(text)[: self.fetch_chars]
        return str(value or "")[: self.fetch_chars]

    # ------------------------------------------------------------------ storage
    def _save(self, report: ResearchReport) -> str:
        report_id = new_id("res")
        with self._lock:
            self._conn.execute(
                "INSERT INTO research_reports(id, ts, question, report, findings, sources, verified) "
                "VALUES (?,?,?,?,?,?,?)",
                (
                    report_id,
                    report.created_at,
                    report.question,
                    report.report,
                    json.dumps([finding.to_dict() for finding in report.findings], ensure_ascii=False),
                    json.dumps(report.sources, ensure_ascii=False),
                    report.verified,
                ),
            )
            self._conn.commit()
        return report_id

    def list(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, ts, question, verified FROM research_reports ORDER BY ts DESC LIMIT ?",
                (max(1, min(int(limit), 100)),),
            ).fetchall()
        return [dict(row) for row in rows]

    def get(self, report_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM research_reports WHERE id=?", (report_id,)
            ).fetchone()
        if row is None:
            return None
        try:
            findings = json.loads(row["findings"] or "[]")
        except json.JSONDecodeError:
            findings = []
        try:
            sources = json.loads(row["sources"] or "[]")
        except json.JSONDecodeError:
            sources = []
        return {
            "id": row["id"],
            "ts": row["ts"],
            "question": row["question"],
            "report": row["report"],
            "findings": findings,
            "sources": sources,
            "verified": row["verified"],
        }

    def close(self) -> None:
        with self._lock:
            self._conn.close()


def _default_fetch(url: str) -> str:
    try:
        from ..toolkit.builtin import _fetch_url

        return str(_fetch_url(url).get("text") or "")
    except Exception:
        return ""
