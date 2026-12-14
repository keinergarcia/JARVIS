"""Hybrid long-term memory: durable facts, episodes and FTS5 retrieval.

Design goals:

* One fact per (scope, key), with supersession instead of silent overwrite.
* Deduplication by normalized value and near-duplicate similarity.
* Lexical retrieval through SQLite FTS5/BM25, plus optional embeddings.
* Recency and importance in the final score, not just text match.
* Consolidation that merges duplicates and expires low-value noise.

Embeddings are optional: pass an ``embed`` callable (for example a local
embedding model) and the same code stores and uses vectors. Without it, memory
still works and stays fully local.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import math
import re
import sqlite3
import threading
import time
import unicodedata
from pathlib import Path
from typing import Any, Callable

from ..config import DATA_DIR, ensure_dirs
from ..util import new_id, safe_json, truncate

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;

CREATE TABLE IF NOT EXISTS mem_facts (
    id TEXT PRIMARY KEY,
    scope TEXT NOT NULL DEFAULT 'user',
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    key_norm TEXT NOT NULL,
    value_norm TEXT NOT NULL,
    confidence REAL NOT NULL DEFAULT 0.8,
    importance REAL NOT NULL DEFAULT 0.5,
    source TEXT NOT NULL DEFAULT 'user',
    tags TEXT NOT NULL DEFAULT '[]',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    superseded_by TEXT,
    embedding TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_facts_scope_key ON mem_facts(scope, key_norm);
CREATE INDEX IF NOT EXISTS idx_facts_active ON mem_facts(scope, superseded_by, updated_at DESC);

CREATE VIRTUAL TABLE IF NOT EXISTS mem_facts_fts USING fts5(
    fact_id UNINDEXED, key, value, tokenize='unicode61 remove_diacritics 2'
);

CREATE TABLE IF NOT EXISTS mem_episodes (
    id TEXT PRIMARY KEY,
    scope TEXT NOT NULL DEFAULT 'user',
    role TEXT NOT NULL DEFAULT 'assistant',
    content TEXT NOT NULL,
    metadata TEXT NOT NULL DEFAULT '{}',
    importance REAL NOT NULL DEFAULT 0.5,
    created_at REAL NOT NULL,
    embedding TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_episodes_scope ON mem_episodes(scope, created_at DESC);

CREATE VIRTUAL TABLE IF NOT EXISTS mem_episodes_fts USING fts5(
    episode_id UNINDEXED, content, tokenize='unicode61 remove_diacritics 2'
);
"""

_TOKEN_RE = re.compile(r"[\wáéíóúüñ]+", re.UNICODE)


def normalize(text: str) -> str:
    value = unicodedata.normalize("NFKD", str(text or "").casefold())
    value = "".join(char for char in value if not unicodedata.combining(char))
    value = re.sub(r"[^\w\s]+", " ", value, flags=re.UNICODE)
    return re.sub(r"\s+", " ", value).strip()


def _tokens(text: str) -> set[str]:
    return {token for token in _TOKEN_RE.findall(normalize(text)) if len(token) > 1}


def _jaccard(left: str, right: str) -> float:
    a, b = _tokens(left), _tokens(right)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _similarity(left: str, right: str) -> float:
    left_n, right_n = normalize(left), normalize(right)
    if not left_n or not right_n:
        return 0.0
    if left_n == right_n:
        return 1.0
    ratio = difflib.SequenceMatcher(None, left_n, right_n).ratio()
    return max(ratio, _jaccard(left_n, right_n))


def _cosine(left: list[float], right: list[float]) -> float:
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    norm_left = math.sqrt(sum(a * a for a in left))
    norm_right = math.sqrt(sum(b * b for b in right))
    if norm_left <= 0 or norm_right <= 0:
        return 0.0
    return dot / (norm_left * norm_right)


def _fts_query(query: str) -> str:
    tokens = [token for token in _TOKEN_RE.findall(normalize(query)) if len(token) > 1]
    if not tokens:
        return ""
    return " OR ".join(f'"{token}"' for token in tokens[:12])


class SemanticMemory:
    def __init__(
        self,
        path: Path | str | None = None,
        *,
        embed: Callable[[str], list[float]] | None = None,
        bus: Any | None = None,
    ) -> None:
        ensure_dirs()
        self.path = Path(path) if path else DATA_DIR / "jarvis.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.embed = embed
        self.bus = bus
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=20)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    # ------------------------------------------------------------------ events
    def _publish(self, type_: str, summary: str, data: dict[str, Any]) -> None:
        if self.bus is None:
            return
        try:
            from ..events import Event

            self.bus.publish(Event(type=type_, summary=summary, data=data))
        except Exception:
            pass

    # ------------------------------------------------------------------ embeddings
    def _embedding(self, text: str) -> str:
        if self.embed is None:
            return ""
        try:
            vector = [float(item) for item in self.embed(text)]
        except Exception:
            return ""
        return json.dumps(vector)[:200_000]

    @staticmethod
    def _vector(value: str) -> list[float]:
        if not value:
            return []
        try:
            parsed = json.loads(value)
            return [float(item) for item in parsed] if isinstance(parsed, list) else []
        except (TypeError, ValueError, json.JSONDecodeError):
            return []

    # ------------------------------------------------------------------ facts
    def remember(
        self,
        *,
        scope: str,
        key: str,
        value: str,
        confidence: float = 0.8,
        importance: float = 0.5,
        source: str = "user",
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        key = (key or "").strip()
        value = (value or "").strip()
        if not key or not value:
            raise ValueError("La memoria necesita key y value")
        scope = (scope or "user").strip().lower()
        key_norm = normalize(key)
        value_norm = normalize(value)
        now = time.time()
        embedding = self._embedding(f"{key}: {value}")

        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM mem_facts WHERE scope=? AND key_norm=? AND superseded_by IS NULL "
                "ORDER BY updated_at DESC LIMIT 1",
                (scope, key_norm),
            ).fetchone()

            if row is not None and _similarity(row["value"], value) >= 0.92:
                self._conn.execute(
                    "UPDATE mem_facts SET value=?, value_norm=?, confidence=?, importance=?, "
                    "updated_at=?, tags=?, embedding=? WHERE id=?",
                    (
                        value,
                        value_norm,
                        max(float(confidence), float(row["confidence"])),
                        max(float(importance), float(row["importance"])),
                        now,
                        json.dumps(tags or json.loads(row["tags"] or "[]"), ensure_ascii=False),
                        embedding or row["embedding"],
                        row["id"],
                    ),
                )
                self._reindex_fact(row["id"], key, value)
                self._conn.commit()
                return self.get(row["id"]) or {}

            # Same value under a different key: keep one durable fact.
            duplicate = self._find_duplicate(scope, value_norm, exclude=row["id"] if row else "")
            if duplicate is not None:
                self._conn.execute(
                    "UPDATE mem_facts SET key=?, key_norm=?, updated_at=?, importance=?, confidence=? "
                    "WHERE id=?",
                    (
                        key,
                        key_norm,
                        now,
                        max(float(importance), float(duplicate["importance"])),
                        max(float(confidence), float(duplicate["confidence"])),
                        duplicate["id"],
                    ),
                )
                self._reindex_fact(duplicate["id"], key, duplicate["value"])
                self._conn.commit()
                return self.get(duplicate["id"]) or {}

            fact_id = new_id("mem")
            if row is not None:
                self._conn.execute(
                    "UPDATE mem_facts SET superseded_by=?, updated_at=? WHERE id=?",
                    (fact_id, now, row["id"]),
                )
            self._conn.execute(
                "INSERT INTO mem_facts(id, scope, key, value, key_norm, value_norm, confidence, "
                "importance, source, tags, created_at, updated_at, embedding) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    fact_id,
                    scope,
                    key,
                    value,
                    key_norm,
                    value_norm,
                    float(confidence),
                    float(importance),
                    source,
                    json.dumps(tags or [], ensure_ascii=False),
                    now,
                    now,
                    embedding,
                ),
            )
            self._index_fact(fact_id, key, value)
            self._conn.commit()
        record = self.get(fact_id) or {}
        self._publish(
            "memory.fact",
            f"Memoria actualizada: {key}",
            {"id": fact_id, "scope": scope, "key": key},
        )
        return record

    def _find_duplicate(self, scope: str, value_norm: str, *, exclude: str = "") -> sqlite3.Row | None:
        rows = self._conn.execute(
            "SELECT * FROM mem_facts WHERE scope=? AND superseded_by IS NULL AND id != ?",
            (scope, exclude or ""),
        ).fetchall()
        for row in rows:
            if row["value_norm"] == value_norm:
                return row
        return None

    def _index_fact(self, fact_id: str, key: str, value: str) -> None:
        try:
            self._conn.execute(
                "INSERT INTO mem_facts_fts(fact_id, key, value) VALUES (?,?,?)",
                (fact_id, key, value),
            )
        except sqlite3.Error:
            pass

    def _reindex_fact(self, fact_id: str, key: str, value: str) -> None:
        try:
            self._conn.execute("DELETE FROM mem_facts_fts WHERE fact_id=?", (fact_id,))
        except sqlite3.Error:
            pass
        self._index_fact(fact_id, key, value)

    def get(self, fact_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM mem_facts WHERE id=?", (fact_id,)).fetchone()
        return self._fact_row(row) if row else None

    def _fact_row(self, row: sqlite3.Row) -> dict[str, Any]:
        try:
            tags = json.loads(row["tags"] or "[]")
        except json.JSONDecodeError:
            tags = []
        return {
            "id": row["id"],
            "type": "fact",
            "scope": row["scope"],
            "key": row["key"],
            "value": row["value"],
            "confidence": row["confidence"],
            "importance": row["importance"],
            "source": row["source"],
            "tags": tags,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "superseded_by": row["superseded_by"],
        }

    def profile(self, scope: str = "user", limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM mem_facts WHERE scope=? AND superseded_by IS NULL "
                "ORDER BY importance DESC, updated_at DESC LIMIT ?",
                ((scope or "user").lower(), max(1, min(int(limit), 200))),
            ).fetchall()
        return [self._fact_row(row) for row in rows]

    def forget(self, fact_id: str) -> bool:
        with self._lock:
            row = self._conn.execute("SELECT key, value FROM mem_facts WHERE id=?", (fact_id,)).fetchone()
            cursor = self._conn.execute("DELETE FROM mem_facts WHERE id=?", (fact_id,))
            try:
                self._conn.execute("DELETE FROM mem_facts_fts WHERE fact_id=?", (fact_id,))
            except sqlite3.Error:
                pass
            self._conn.commit()
        if row:
            self._publish("memory.forgot", "Hecho olvidado", {"id": fact_id, "key": row["key"]})
        return bool(cursor.rowcount)

    # ------------------------------------------------------------------ episodes
    def remember_episode(
        self,
        content: str,
        *,
        scope: str = "user",
        role: str = "assistant",
        metadata: dict[str, Any] | None = None,
        importance: float = 0.4,
    ) -> dict[str, Any]:
        content = (content or "").strip()
        if not content:
            raise ValueError("El episodio está vacío")
        episode_id = new_id("epi")
        now = time.time()
        embedding = self._embedding(content)
        with self._lock:
            self._conn.execute(
                "INSERT INTO mem_episodes(id, scope, role, content, metadata, importance, created_at, embedding) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (
                    episode_id,
                    (scope or "user").lower(),
                    role,
                    content,
                    json.dumps(safe_json(metadata or {}), ensure_ascii=False),
                    float(importance),
                    now,
                    embedding,
                ),
            )
            try:
                self._conn.execute(
                    "INSERT INTO mem_episodes_fts(episode_id, content) VALUES (?,?)",
                    (episode_id, content),
                )
            except sqlite3.Error:
                pass
            self._conn.commit()
        return {
            "id": episode_id,
            "type": "episode",
            "scope": scope,
            "role": role,
            "content": truncate(content, 4000),
            "importance": importance,
            "created_at": now,
        }

    # ------------------------------------------------------------------ search
    def search(
        self,
        query: str,
        *,
        scope: str | None = None,
        limit: int = 8,
        include_episodes: bool = True,
    ) -> list[dict[str, Any]]:
        query = (query or "").strip()
        if not query:
            return []
        limit = max(1, min(int(limit), 50))
        query_vector = self._vector(self._embedding(query)) if self.embed else []
        fact_rows = self._search_facts(query, scope, limit * 4, query_vector)
        episode_rows = (
            self._search_episodes(query, scope, limit * 2, query_vector)
            if include_episodes
            else []
        )
        merged = fact_rows + episode_rows
        merged.sort(key=lambda item: item["score"], reverse=True)
        return merged[:limit]

    def _search_facts(
        self,
        query: str,
        scope: str | None,
        limit: int,
        query_vector: list[float],
    ) -> list[dict[str, Any]]:
        rows: list[sqlite3.Row] = []
        fts = _fts_query(query)
        if fts:
            try:
                with self._lock:
                    rows = self._conn.execute(
                        "SELECT f.*, bm25(mem_facts_fts) AS rank FROM mem_facts_fts "
                        "JOIN mem_facts f ON f.id = mem_facts_fts.fact_id "
                        "WHERE mem_facts_fts MATCH ? AND f.superseded_by IS NULL "
                        + ("AND f.scope = ? " if scope else "")
                        + "ORDER BY rank LIMIT ?",
                        ((fts, scope, limit) if scope else (fts, limit)),
                    ).fetchall()
            except sqlite3.Error:
                rows = []
        if not rows:
            like = f"%{normalize(query)[:80]}%"
            with self._lock:
                rows = self._conn.execute(
                    "SELECT * FROM mem_facts WHERE superseded_by IS NULL AND "
                    "(key_norm LIKE ? OR value_norm LIKE ?) "
                    + ("AND scope = ? " if scope else "")
                    + "ORDER BY updated_at DESC LIMIT ?",
                    ((like, like, scope, limit) if scope else (like, like, limit)),
                ).fetchall()
        if not rows and query_vector:
            # No lexical hit: score the active facts semantically instead of
            # returning nothing. This is the whole point of hybrid retrieval.
            with self._lock:
                rows = self._conn.execute(
                    "SELECT * FROM mem_facts WHERE superseded_by IS NULL "
                    + ("AND scope = ? " if scope else "")
                    + "ORDER BY updated_at DESC LIMIT 200",
                    (scope,) if scope else (),
                ).fetchall()

        now = time.time()
        results: list[dict[str, Any]] = []
        for row in rows:
            lexical = 1.0
            rank = row["rank"] if "rank" in row.keys() and row["rank"] is not None else None
            if rank is not None:
                lexical = 1.0 / (1.0 + max(0.0, float(rank)))
            else:
                lexical = max(
                    _similarity(query, row["key"]),
                    _similarity(query, row["value"]),
                )
            semantic = 0.0
            if query_vector:
                semantic = _cosine(query_vector, self._vector(row["embedding"]))
            age_days = max(0.0, (now - float(row["updated_at"])) / 86400.0)
            recency = math.exp(-age_days / 30.0)
            score = 0.45 * semantic + 0.25 * lexical + 0.15 * recency + 0.15 * float(row["importance"])
            item = self._fact_row(row)
            item["score"] = round(score, 4)
            item["lexical"] = round(lexical, 4)
            item["semantic"] = round(semantic, 4)
            results.append(item)
        return results

    def _search_episodes(
        self,
        query: str,
        scope: str | None,
        limit: int,
        query_vector: list[float],
    ) -> list[dict[str, Any]]:
        fts = _fts_query(query)
        rows: list[sqlite3.Row] = []
        if fts:
            try:
                with self._lock:
                    rows = self._conn.execute(
                        "SELECT e.*, bm25(mem_episodes_fts) AS rank FROM mem_episodes_fts "
                        "JOIN mem_episodes e ON e.id = mem_episodes_fts.episode_id "
                        "WHERE mem_episodes_fts MATCH ? "
                        + ("AND e.scope = ? " if scope else "")
                        + "ORDER BY rank LIMIT ?",
                        ((fts, scope, limit) if scope else (fts, limit)),
                    ).fetchall()
            except sqlite3.Error:
                rows = []
        if not rows:
            like = f"%{normalize(query)[:80]}%"
            with self._lock:
                rows = self._conn.execute(
                    "SELECT * FROM mem_episodes WHERE content LIKE ? "
                    + ("AND scope = ? " if scope else "")
                    + "ORDER BY created_at DESC LIMIT ?",
                    ((like, scope, limit) if scope else (like, limit)),
                ).fetchall()

        now = time.time()
        results: list[dict[str, Any]] = []
        for row in rows:
            lexical = 1.0
            rank = row["rank"] if "rank" in row.keys() and row["rank"] is not None else None
            if rank is not None:
                lexical = 1.0 / (1.0 + max(0.0, float(rank)))
            else:
                lexical = _similarity(query, row["content"])
            semantic = 0.0
            if query_vector:
                semantic = _cosine(query_vector, self._vector(row["embedding"]))
            age_days = max(0.0, (now - float(row["created_at"])) / 86400.0)
            recency = math.exp(-age_days / 14.0)
            score = 0.45 * semantic + 0.30 * lexical + 0.15 * recency + 0.10 * float(row["importance"])
            try:
                metadata = json.loads(row["metadata"] or "{}")
            except json.JSONDecodeError:
                metadata = {}
            results.append(
                {
                    "id": row["id"],
                    "type": "episode",
                    "scope": row["scope"],
                    "role": row["role"],
                    "content": truncate(row["content"], 2000),
                    "metadata": metadata,
                    "importance": row["importance"],
                    "created_at": row["created_at"],
                    "score": round(score, 4),
                    "lexical": round(lexical, 4),
                    "semantic": round(semantic, 4),
                }
            )
        return results

    # ------------------------------------------------------------------ maintenance
    def consolidate(self, scope: str | None = None) -> dict[str, int]:
        """Merge exact duplicates and expire low-value stale facts."""
        merged = 0
        expired = 0
        now = time.time()
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM mem_facts WHERE superseded_by IS NULL "
                + ("AND scope = ? " if scope else "")
                + "ORDER BY updated_at DESC",
                (scope,) if scope else (),
            ).fetchall()
            seen: dict[tuple[str, str], sqlite3.Row] = {}
            for row in rows:
                bucket = (row["scope"], row["value_norm"])
                keeper = seen.get(bucket)
                if keeper is None:
                    seen[bucket] = row
                    continue
                # Same normalized value: keep the newest, mark the older as superseded.
                winner, loser = (row, keeper) if row["updated_at"] > keeper["updated_at"] else (keeper, row)
                self._conn.execute(
                    "UPDATE mem_facts SET superseded_by=?, updated_at=? WHERE id=?",
                    (winner["id"], now, loser["id"]),
                )
                seen[bucket] = winner
                merged += 1
            cursor = self._conn.execute(
                "DELETE FROM mem_facts WHERE importance < 0.05 AND updated_at < ? "
                + ("AND scope = ?" if scope else ""),
                ((now - 180 * 86400, scope) if scope else (now - 180 * 86400,)),
            )
            expired += int(cursor.rowcount or 0)
            self._conn.commit()
        self._publish(
            "memory.consolidated",
            "Memoria consolidada",
            {"merged": merged, "expired": expired},
        )
        return {"merged": merged, "expired": expired}

    def stats(self) -> dict[str, Any]:
        with self._lock:
            facts = self._conn.execute(
                "SELECT COUNT(*) AS n FROM mem_facts WHERE superseded_by IS NULL"
            ).fetchone()["n"]
            superseded = self._conn.execute(
                "SELECT COUNT(*) AS n FROM mem_facts WHERE superseded_by IS NOT NULL"
            ).fetchone()["n"]
            episodes = self._conn.execute("SELECT COUNT(*) AS n FROM mem_episodes").fetchone()["n"]
        return {
            "facts": int(facts),
            "superseded": int(superseded),
            "episodes": int(episodes),
            "embeddings": bool(self.embed),
        }

    def close(self) -> None:
        with self._lock:
            self._conn.close()
