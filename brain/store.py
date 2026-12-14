from __future__ import annotations

import hashlib
import json
import math
import shutil
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterable

from jarvis.util import new_id, safe_json, truncate

from .extract import content_hash, normalize, query_tokens, summarize

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS brain_nodes (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    source_type TEXT NOT NULL DEFAULT 'unknown',
    source_id TEXT NOT NULL DEFAULT '',
    source_path TEXT NOT NULL DEFAULT '',
    source_hash TEXT NOT NULL DEFAULT '',
    project TEXT NOT NULL DEFAULT '',
    confidence REAL NOT NULL DEFAULT 0.7,
    importance REAL NOT NULL DEFAULT 0.5,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    valid_from REAL NOT NULL,
    valid_to REAL,
    version INTEGER NOT NULL DEFAULT 1,
    supersedes_id TEXT,
    content_hash TEXT NOT NULL DEFAULT '',
    seen_count INTEGER NOT NULL DEFAULT 1,
    metadata TEXT NOT NULL DEFAULT '{}',
    embedding TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_brain_kind ON brain_nodes(kind, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_brain_project ON brain_nodes(project, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_brain_source ON brain_nodes(source_type, source_id);
CREATE INDEX IF NOT EXISTS idx_brain_valid ON brain_nodes(valid_to, updated_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_brain_dedupe ON brain_nodes(source_type, source_id, content_hash);

CREATE VIRTUAL TABLE IF NOT EXISTS brain_fts USING fts5(
    node_id UNINDEXED, title, summary, content,
    tokenize='unicode61 remove_diacritics 2'
);

CREATE TABLE IF NOT EXISTS brain_edges (
    id TEXT PRIMARY KEY,
    src TEXT NOT NULL,
    dst TEXT NOT NULL,
    relation TEXT NOT NULL,
    weight REAL NOT NULL DEFAULT 0.5,
    confidence REAL NOT NULL DEFAULT 0.7,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    metadata TEXT NOT NULL DEFAULT '{}',
    UNIQUE(src, dst, relation)
);
CREATE INDEX IF NOT EXISTS idx_brain_edges_src ON brain_edges(src);
CREATE INDEX IF NOT EXISTS idx_brain_edges_dst ON brain_edges(dst);

CREATE TABLE IF NOT EXISTS brain_entities (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    normalized TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL DEFAULT 'entity',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    metadata TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS brain_node_entities (
    node_id TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'mention',
    created_at REAL NOT NULL,
    UNIQUE(node_id, entity_id, role)
);
CREATE INDEX IF NOT EXISTS idx_brain_node_entities_node ON brain_node_entities(node_id);
CREATE INDEX IF NOT EXISTS idx_brain_node_entities_entity ON brain_node_entities(entity_id);

CREATE TABLE IF NOT EXISTS brain_versions (
    id TEXT PRIMARY KEY,
    node_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    source_hash TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    metadata TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_brain_versions_node ON brain_versions(node_id, version DESC);

CREATE TABLE IF NOT EXISTS brain_events (
    id TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    type TEXT NOT NULL,
    node_id TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL,
    data TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_brain_events_ts ON brain_events(ts DESC);

CREATE TABLE IF NOT EXISTS brain_sources (
    id TEXT PRIMARY KEY,
    path TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL DEFAULT 'file',
    mtime REAL NOT NULL DEFAULT 0,
    size INTEGER NOT NULL DEFAULT 0,
    hash TEXT NOT NULL DEFAULT '',
    last_ingest_at REAL,
    status TEXT NOT NULL DEFAULT 'pending',
    error TEXT NOT NULL DEFAULT '',
    metadata TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS brain_feedback (
    id TEXT PRIMARY KEY,
    node_id TEXT NOT NULL,
    rating INTEGER NOT NULL,
    comment TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    metadata TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_brain_feedback_node ON brain_feedback(node_id, created_at DESC);
"""


def _json(value: Any) -> str:
    return json.dumps(safe_json(value or {}), ensure_ascii=False)


#: Los documentos completos responden a demasiadas consultas genéricas; sus
#: fragmentos y los episodios concretos deben ganar el contexto de voz.
KIND_FACTORS = {
    "document_chunk": 1.12,
    "procedure": 1.06,
    "procedural": 1.06,
    "decision": 1.03,
    "solution": 1.03,
    "episode": 1.0,
    "semantic": 0.98,
    "project": 0.9,
    "document": 0.52,
    "entity": 0.42,
}


def _loads(value: str | None) -> dict[str, Any]:
    try:
        parsed = json.loads(value or "{}")
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


class BrainStore:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=30)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    # ------------------------------------------------------------------ helpers
    def _node_from_row(self, row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        data["metadata"] = _loads(data.get("metadata"))
        try:
            data["embedding"] = json.loads(data.get("embedding") or "[]")
        except Exception:
            data["embedding"] = []
        return data

    def _fts_delete(self, node_id: str) -> None:
        self._conn.execute("DELETE FROM brain_fts WHERE node_id = ?", (node_id,))

    def _fts_insert(self, node: dict[str, Any]) -> None:
        self._conn.execute(
            "INSERT INTO brain_fts(node_id, title, summary, content) VALUES (?,?,?,?)",
            (node["id"], node.get("title", ""), node.get("summary", ""), node.get("content", "")),
        )

    def _fts_refresh(self, node_id: str) -> None:
        """Reindexa un nodo tras cambiar su título o resumen."""
        row = self._conn.execute(
            "SELECT id,title,summary,content FROM brain_nodes WHERE id=?",
            (node_id,),
        ).fetchone()
        self._conn.execute("DELETE FROM brain_fts WHERE node_id=?", (node_id,))
        if row is not None:
            self._conn.execute(
                "INSERT INTO brain_fts(node_id, title, summary, content) VALUES (?,?,?,?)",
                (row["id"], row["title"], row["summary"], row["content"]),
            )

    def repair_fts(self) -> dict[str, int]:
        """Sincroniza el índice FTS con ``brain_nodes``.

        Elimina entradas huérfanas (su nodo ya no existe) y añade nodos que
        hayan quedado sin indexar. Es idempotente y barato.
        """
        with self._lock:
            removed = self._conn.execute(
                "DELETE FROM brain_fts WHERE node_id NOT IN (SELECT id FROM brain_nodes)"
            ).rowcount
            added = self._conn.execute(
                "INSERT INTO brain_fts(node_id, title, summary, content) "
                "SELECT n.id, n.title, n.summary, n.content FROM brain_nodes n "
                "WHERE NOT EXISTS (SELECT 1 FROM brain_fts f WHERE f.node_id = n.id)"
            ).rowcount
            self._conn.commit()
            return {
                "orphans_removed": int(removed or 0),
                "missing_added": int(added or 0),
            }

    def _add_version(
        self,
        node: dict[str, Any],
        *,
        reason: str = "",
        created_at: float | None = None,
    ) -> None:
        self._conn.execute(
            "INSERT INTO brain_versions(id, node_id, version, title, content, source_hash, created_at, reason, metadata) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (
                new_id("bver"),
                node["id"],
                int(node.get("version") or 1),
                node.get("title", ""),
                node.get("content", ""),
                node.get("source_hash", ""),
                float(created_at or time.time()),
                reason,
                _json(node.get("metadata")),
            ),
        )

    # -------------------------------------------------------------------- nodes
    def upsert_node(
        self,
        *,
        kind: str,
        content: str,
        title: str = "",
        summary: str = "",
        source_type: str = "unknown",
        source_id: str = "",
        source_path: str = "",
        source_hash: str = "",
        project: str = "",
        confidence: float = 0.7,
        importance: float = 0.5,
        created_at: float | None = None,
        metadata: dict[str, Any] | None = None,
        embedding: Iterable[float] | None = None,
        reason: str = "",
        refresh_title: bool = False,
    ) -> dict[str, Any]:
        content = str(content or "").strip()
        if not content:
            raise ValueError("El recuerdo está vacío")
        now = time.time()
        created = float(created_at or now)
        digest = content_hash(content)
        source_id = str(source_id or f"api:{new_id('src')}")
        title = truncate(str(title or "").strip() or summarize(content, 110) or "Recuerdo", 180)
        summary = truncate(str(summary or "").strip() or summarize(content), 500)
        source_hash = str(source_hash or digest)
        embedding_json = json.dumps([float(item) for item in embedding], ensure_ascii=False) if embedding else ""
        with self._lock:
            active = self._conn.execute(
                "SELECT * FROM brain_nodes WHERE source_type=? AND source_id=? AND valid_to IS NULL "
                "ORDER BY updated_at DESC LIMIT 1",
                (source_type, source_id),
            ).fetchone()
            if active is not None:
                old = self._node_from_row(active)
                if old.get("content_hash") == digest:
                    merged = {**old.get("metadata", {}), **(metadata or {})}
                    self._conn.execute(
                        "UPDATE brain_nodes SET updated_at=?, seen_count=seen_count+1, confidence=MAX(confidence,?), "
                        "importance=MAX(importance,?), metadata=?, embedding=CASE WHEN ?!='' THEN ? ELSE embedding END, "
                        "title=CASE WHEN ? THEN ? ELSE title END, "
                        "summary=CASE WHEN ? THEN ? ELSE summary END "
                        "WHERE id=?",
                        (
                            now, float(confidence), float(importance), _json(merged),
                            embedding_json, embedding_json,
                            int(bool(refresh_title)), title,
                            int(bool(refresh_title)), summary,
                            old["id"],
                        ),
                    )
                    if refresh_title:
                        self._fts_refresh(str(old["id"]))
                    self._conn.commit()
                    row = self._conn.execute("SELECT * FROM brain_nodes WHERE id=?", (old["id"],)).fetchone()
                    return self._node_from_row(row) if row else old

                version = int(old.get("version") or 1) + 1
                self._conn.execute(
                    "UPDATE brain_nodes SET valid_to=?, updated_at=? WHERE id=?",
                    (now, now, old["id"]),
                )
                supersedes = old["id"]
            else:
                version = 1
                supersedes = ""
            # Si el mismo contenido ya existió y fue invalidado, se reactiva
            # en lugar de violar el índice único de deduplicación.
            previous_same = self._conn.execute(
                "SELECT * FROM brain_nodes WHERE source_type=? AND source_id=? AND content_hash=? ORDER BY updated_at DESC LIMIT 1",
                (source_type, source_id, digest),
            ).fetchone()
            if previous_same is not None:
                previous = self._node_from_row(previous_same)
                self._conn.execute(
                    "UPDATE brain_nodes SET valid_to=NULL, updated_at=?, seen_count=seen_count+1, "
                    "confidence=MAX(confidence,?), importance=MAX(importance,?), metadata=?, "
                    "title=CASE WHEN ? THEN ? ELSE title END, "
                    "summary=CASE WHEN ? THEN ? ELSE summary END WHERE id=?",
                    (
                        now, float(confidence), float(importance),
                        _json({**previous.get("metadata", {}), **(metadata or {})}),
                        int(bool(refresh_title)), title,
                        int(bool(refresh_title)), summary,
                        previous["id"],
                    ),
                )
                if refresh_title:
                    self._fts_refresh(str(previous["id"]))
                self._conn.commit()
                row = self._conn.execute("SELECT * FROM brain_nodes WHERE id=?", (previous["id"],)).fetchone()
                return self._node_from_row(row) if row else previous
            node_id = new_id("bnd")
            node = {
                "id": node_id,
                "kind": kind,
                "title": title,
                "content": content,
                "summary": summary,
                "source_type": source_type,
                "source_id": source_id,
                "source_path": source_path,
                "source_hash": source_hash,
                "project": project,
                "confidence": max(0.0, min(1.0, float(confidence))),
                "importance": max(0.0, min(1.0, float(importance))),
                "created_at": created,
                "updated_at": now,
                "valid_from": created,
                "valid_to": None,
                "version": version,
                "supersedes_id": supersedes or None,
                "content_hash": digest,
                "seen_count": 1,
                "metadata": metadata or {},
                "embedding": embedding_json,
            }
            if active is not None:
                # La nueva fila conserva el historial de la línea temporal
                # anterior, no solo su propio contenido.
                for old_version in self._conn.execute(
                    "SELECT version,title,content,source_hash,created_at,reason,metadata "
                    "FROM brain_versions WHERE node_id=? ORDER BY version",
                    (supersedes,),
                ).fetchall():
                    self._conn.execute(
                        "INSERT INTO brain_versions(id,node_id,version,title,content,source_hash,created_at,reason,metadata) "
                        "VALUES (?,?,?,?,?,?,?,?,?)",
                        (
                            new_id("bver"), node_id, int(old_version["version"]),
                            old_version["title"], old_version["content"], old_version["source_hash"],
                            float(old_version["created_at"]), f"lineage: {old_version['reason']}",
                            old_version["metadata"],
                        ),
                    )
            self._conn.execute(
                "INSERT INTO brain_nodes(id,kind,title,content,summary,source_type,source_id,source_path,source_hash,"
                "project,confidence,importance,created_at,updated_at,valid_from,valid_to,version,supersedes_id,"
                "content_hash,seen_count,metadata,embedding) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    node_id, kind, title, content, summary, source_type, source_id, source_path,
                    source_hash, project, node["confidence"], node["importance"], created, now, created,
                    None, version, supersedes or None, digest, 1, _json(metadata), embedding_json,
                ),
            )
            self._fts_insert(node)
            self._add_version(node, reason=reason or ("created" if version == 1 else "updated"), created_at=now)
            self._conn.commit()
            return node

    def get_node(self, node_id: str, *, include_history: bool = True) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM brain_nodes WHERE id=?", (node_id,)).fetchone()
            if row is None:
                return None
            node = self._node_from_row(row)
            if not include_history and node.get("valid_to"):
                return None
            node["entities"] = [
                dict(item)
                for item in self._conn.execute(
                    "SELECT e.id,e.name,e.kind,n.role FROM brain_entities e "
                    "JOIN brain_node_entities n ON n.entity_id=e.id WHERE n.node_id=?",
                    (node_id,),
                )
            ]
            node["versions"] = [
                dict(item)
                for item in self._conn.execute(
                    "SELECT id,version,title,source_hash,created_at,reason FROM brain_versions "
                    "WHERE node_id=? ORDER BY version DESC",
                    (node_id,),
                )
            ]
            node["feedback"] = [
                dict(item)
                for item in self._conn.execute(
                    "SELECT id,rating,comment,created_at FROM brain_feedback WHERE node_id=? ORDER BY created_at DESC LIMIT 20",
                    (node_id,),
                )
            ]
            node["connections"] = [
                dict(item)
                for item in self._conn.execute(
                    "SELECT e.id,e.src,e.dst,e.relation,e.weight,e.confidence,e.updated_at,"
                    "CASE WHEN e.src=? THEN e.dst ELSE e.src END AS neighbor_id,"
                    "CASE WHEN e.src=? THEN nd.title ELSE ns.title END AS neighbor_title,"
                    "CASE WHEN e.src=? THEN nd.kind ELSE ns.kind END AS neighbor_kind "
                    "FROM brain_edges e "
                    "LEFT JOIN brain_nodes ns ON ns.id=e.src LEFT JOIN brain_nodes nd ON nd.id=e.dst "
                    "WHERE e.src=? OR e.dst=? ORDER BY e.updated_at DESC LIMIT 80",
                    (node_id, node_id, node_id, node_id, node_id),
                )
            ]
            node.pop("embedding", None)
            return node

    def invalidate_source_children(self, source_path: str, *, kind: str = "") -> int:
        with self._lock:
            if kind:
                cursor = self._conn.execute(
                    "UPDATE brain_nodes SET valid_to=?, updated_at=? WHERE source_path=? AND kind=? AND valid_to IS NULL",
                    (time.time(), time.time(), source_path, kind),
                )
            else:
                cursor = self._conn.execute(
                    "UPDATE brain_nodes SET valid_to=?, updated_at=? WHERE source_path=? AND valid_to IS NULL",
                    (time.time(), time.time(), source_path),
                )
            self._conn.commit()
            return int(cursor.rowcount or 0)

    # -------------------------------------------------------------------- edges
    def add_edge(
        self,
        src: str,
        dst: str,
        relation: str,
        *,
        weight: float = 0.5,
        confidence: float = 0.7,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        if not src or not dst or src == dst:
            return
        now = time.time()
        with self._lock:
            self._conn.execute(
                "INSERT INTO brain_edges(id,src,dst,relation,weight,confidence,created_at,updated_at,metadata) "
                "VALUES (?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(src,dst,relation) DO UPDATE SET "
                "weight=MAX(brain_edges.weight, excluded.weight), "
                "confidence=MAX(brain_edges.confidence, excluded.confidence), "
                "updated_at=excluded.updated_at, metadata=excluded.metadata",
                (new_id("bed"), src, dst, relation, float(weight), float(confidence), now, now, _json(metadata)),
            )
            self._conn.commit()

    # ----------------------------------------------------------------- entities
    def upsert_entity(self, name: str, kind: str = "entity", metadata: dict[str, Any] | None = None) -> str:
        normalized = normalize(name)
        if not normalized:
            return ""
        now = time.time()
        with self._lock:
            self._conn.execute(
                "INSERT INTO brain_entities(id,name,normalized,kind,created_at,updated_at,metadata) "
                "VALUES (?,?,?,?,?,?,?) "
                "ON CONFLICT(normalized) DO UPDATE SET name=excluded.name, kind=excluded.kind, updated_at=excluded.updated_at",
                (new_id("bent"), str(name).strip(), normalized, kind, now, now, _json(metadata)),
            )
            row = self._conn.execute("SELECT id FROM brain_entities WHERE normalized=?", (normalized,)).fetchone()
            self._conn.commit()
            return str(row["id"]) if row else ""

    def link_entity(self, node_id: str, entity_id: str, role: str = "mention") -> None:
        if not node_id or not entity_id:
            return
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO brain_node_entities(node_id,entity_id,role,created_at) VALUES (?,?,?,?)",
                (node_id, entity_id, role, time.time()),
            )
            self._conn.commit()

    def entity_mention_count(self, entity_id: str) -> int:
        if not entity_id:
            return 0
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM brain_node_entities ne "
                "JOIN brain_nodes n ON n.id = ne.node_id "
                "WHERE ne.entity_id=? AND n.valid_to IS NULL",
                (entity_id,),
            ).fetchone()
            return int(row["n"] if row else 0)

    def entity_linked_nodes(self, entity_id: str, *, limit: int = 200) -> list[str]:
        if not entity_id:
            return []
        with self._lock:
            rows = self._conn.execute(
                "SELECT DISTINCT node_id FROM brain_node_entities WHERE entity_id=? LIMIT ?",
                (entity_id, max(1, min(int(limit), 1000))),
            ).fetchall()
            return [str(row["node_id"]) for row in rows]

    def entity_node_ids(self, terms: Iterable[str], *, limit: int = 60) -> list[str]:
        normalized = [normalize(term) for term in terms if normalize(term)]
        if not normalized:
            return []
        with self._lock:
            placeholders = ",".join("?" for _ in normalized)
            rows = self._conn.execute(
                f"SELECT DISTINCT n.node_id FROM brain_entities e "
                f"JOIN brain_node_entities n ON n.entity_id=e.id "
                f"WHERE e.normalized IN ({placeholders}) LIMIT ?",
                (*normalized, max(1, min(int(limit), 200))),
            ).fetchall()
            return [str(row["node_id"]) for row in rows]

    # ------------------------------------------------------------------ sources
    def record_source(
        self,
        path: str,
        *,
        kind: str = "file",
        mtime: float = 0,
        size: int = 0,
        digest: str = "",
        status: str = "ok",
        error: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> None:
        now = time.time()
        with self._lock:
            self._conn.execute(
                "INSERT INTO brain_sources(id,path,kind,mtime,size,hash,last_ingest_at,status,error,metadata) "
                "VALUES (?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(path) DO UPDATE SET kind=excluded.kind, mtime=excluded.mtime, size=excluded.size, "
                "hash=excluded.hash, last_ingest_at=excluded.last_ingest_at, status=excluded.status, "
                "error=excluded.error, metadata=excluded.metadata",
                (new_id("bsrc"), path, kind, float(mtime), int(size), digest, now, status, str(error)[:1000], _json(metadata)),
            )
            self._conn.commit()

    def get_source(self, path: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM brain_sources WHERE path=?", (path,)).fetchone()
            return dict(row) if row else None

    def list_sources(self, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM brain_sources ORDER BY last_ingest_at DESC LIMIT ?",
                (max(1, min(int(limit), 1000)),),
            ).fetchall()
            return [dict(row) for row in rows]

    # ------------------------------------------------------------------- events
    def add_event(self, event_type: str, summary: str, *, node_id: str = "", data: dict[str, Any] | None = None) -> str:
        event_id = new_id("bevt")
        with self._lock:
            self._conn.execute(
                "INSERT INTO brain_events(id,ts,type,node_id,summary,data) VALUES (?,?,?,?,?,?)",
                (event_id, time.time(), event_type, node_id, truncate(summary, 500), _json(data)),
            )
            self._conn.commit()
        return event_id

    def events(self, limit: int = 40) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM brain_events ORDER BY ts DESC LIMIT ?",
                (max(1, min(int(limit), 500)),),
            ).fetchall()
            output = []
            for row in rows:
                item = dict(row)
                item["data"] = _loads(item.get("data"))
                output.append(item)
            return output

    # ------------------------------------------------------------------- search
    @staticmethod
    def _fts_query(query: str, *, require_all: bool = False) -> str:
        tokens = query_tokens(query)
        joiner = " AND " if require_all else " OR "
        return joiner.join('"' + token.replace('"', '""') + '"' for token in tokens)

    def _recent_nodes(self, limit: int, *, include_history: bool = False) -> list[str]:
        where = "" if include_history else "WHERE valid_to IS NULL"
        rows = self._conn.execute(
            f"SELECT id FROM brain_nodes {where} ORDER BY importance DESC, updated_at DESC LIMIT ?",
            (max(1, min(int(limit), 500)),),
        ).fetchall()
        return [str(row["id"]) for row in rows]

    def set_embedding(self, node_id: str, vector: Iterable[float] | None) -> None:
        if not vector:
            return
        with self._lock:
            self._conn.execute(
                "UPDATE brain_nodes SET embedding=? WHERE id=?",
                (json.dumps([float(item) for item in vector], ensure_ascii=False), node_id),
            )
            self._conn.commit()

    @staticmethod
    def _cosine(left: list[float], right: list[float]) -> float:
        if not left or not right or len(left) != len(right):
            return 0.0
        dot = sum(a * b for a, b in zip(left, right))
        norm_left = math.sqrt(sum(a * a for a in left))
        norm_right = math.sqrt(sum(b * b for b in right))
        if norm_left <= 0 or norm_right <= 0:
            return 0.0
        return dot / (norm_left * norm_right)

    def _term_coverage(self, node_ids: list[str], terms: list[str]) -> dict[str, float]:
        """Fracción de términos de la consulta presentes en cada nodo.

        Se consulta en SQL (sin cargar contenido completo en Python) y por
        lotes para respetar el límite de parámetros de SQLite.
        """
        if not node_ids or not terms:
            return {}
        counts = {node_id: 0 for node_id in node_ids}
        unique_terms = list(dict.fromkeys(terms))
        for start in range(0, len(node_ids), 300):
            batch = node_ids[start : start + 300]
            placeholders = ",".join("?" for _ in batch)
            for term in unique_terms:
                pattern = f"%{term}%"
                rows = self._conn.execute(
                    f"SELECT id FROM brain_nodes WHERE id IN ({placeholders}) AND ("
                    "lower(title) LIKE ? OR lower(summary) LIKE ? OR lower(content) LIKE ?)",
                    (*batch, pattern, pattern, pattern),
                ).fetchall()
                for row in rows:
                    node_id = str(row["id"])
                    counts[node_id] = counts.get(node_id, 0) + 1
        total = float(len(unique_terms))
        return {node_id: value / total for node_id, value in counts.items()}

    def search(
        self,
        query: str,
        *,
        limit: int = 8,
        kind: str = "",
        project: str = "",
        min_confidence: float = 0.0,
        include_history: bool = False,
        query_embedding: Iterable[float] | None = None,
    ) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 50))
        candidates: dict[str, float] = {}
        matched: dict[str, str] = {}
        with self._lock:
            terms = query_tokens(query)
            fts = self._fts_query(query)
            if fts:
                try:
                    rows = self._conn.execute(
                        "SELECT node_id, bm25(brain_fts, 0.0, 6.0, 3.0, 1.0) AS rank "
                        "FROM brain_fts WHERE brain_fts MATCH ? ORDER BY rank LIMIT ?",
                        (fts, limit * 12),
                    ).fetchall()
                    for row in rows:
                        # bm25() de FTS5 es negativo: cuanto más negativo, mejor.
                        # La saturación evita que todos los aciertos fuertes se
                        # aplasten en 1.0 y pierdan discriminación.
                        magnitude = abs(float(row["rank"] or 0.0))
                        relevance = min(1.3, magnitude / (magnitude + 4.0))
                        node_id = str(row["node_id"])
                        candidates[node_id] = max(candidates.get(node_id, 0.0), relevance)
                        matched[node_id] = "fts"
                except sqlite3.OperationalError:
                    pass
            if fts and len(terms) > 1:
                try:
                    rows = self._conn.execute(
                        "SELECT node_id, bm25(brain_fts, 0.0, 6.0, 3.0, 1.0) AS rank "
                        "FROM brain_fts WHERE brain_fts MATCH ? ORDER BY rank LIMIT ?",
                        (self._fts_query(query, require_all=True), limit * 8),
                    ).fetchall()
                    for row in rows:
                        node_id = str(row["node_id"])
                        # Coincidencia de todos los términos: señal fuerte.
                        magnitude = abs(float(row["rank"] or 0.0))
                        candidates[node_id] = min(
                            1.3,
                            max(candidates.get(node_id, 0.0), magnitude / (magnitude + 4.0))
                            + 0.12,
                        )
                        matched[node_id] = "fts-all"
                except sqlite3.OperationalError:
                    pass
            if not candidates:
                for node_id in self._recent_nodes(limit * 4, include_history=include_history):
                    candidates[node_id] = 0.05
                    matched[node_id] = "recent"
            for node_id in self.entity_node_ids(terms, limit=limit * 6):
                candidates[node_id] = max(candidates.get(node_id, 0.0), 0.22)
                matched.setdefault(node_id, "entity")
            # La cobertura es una señal secundaria: se calcula solo sobre los
            # candidatos con mejor puntuación base para acotar el coste.
            coverage_ids = [
                node_id
                for node_id, _ in sorted(candidates.items(), key=lambda item: item[1], reverse=True)[:800]
            ]
            coverage = self._term_coverage(coverage_ids, terms)
            top = sorted(candidates.items(), key=lambda item: item[1], reverse=True)[:8]
            if top:
                ids = [item[0] for item in top]
                placeholders = ",".join("?" for _ in ids)
                edge_rows = self._conn.execute(
                    f"SELECT src,dst,weight FROM brain_edges WHERE src IN ({placeholders}) OR dst IN ({placeholders})",
                    (*ids, *ids),
                ).fetchall()
                for row in edge_rows:
                    for node_id in (str(row["src"]), str(row["dst"])):
                        candidates[node_id] = max(
                            candidates.get(node_id, 0.0),
                            min(0.18, 0.04 + float(row["weight"] or 0.0) * 0.08),
                        )
                        matched.setdefault(node_id, "graph")
            if not candidates:
                return []
            ids = list(candidates.keys())
            placeholders = ",".join("?" for _ in ids)
            where = [f"id IN ({placeholders})"]
            params: list[Any] = list(ids)
            if kind:
                where.append("kind=?")
                params.append(kind)
            if project:
                where.append("project=?")
                params.append(project)
            if min_confidence > 0:
                where.append("confidence>=?")
                params.append(float(min_confidence))
            if not include_history:
                where.append("valid_to IS NULL")
            rows = self._conn.execute(
                f"SELECT * FROM brain_nodes WHERE {' AND '.join(where)}",
                tuple(params),
            ).fetchall()
            now = time.time()
            query_vector = [float(item) for item in query_embedding] if query_embedding else []
            output: list[dict[str, Any]] = []
            for row in rows:
                node = self._node_from_row(row)
                base = candidates.get(str(node["id"]), 0.0)
                kind_factor = KIND_FACTORS.get(str(node.get("kind") or ""), 0.85)
                score = base * kind_factor
                # Cobertura de la consulta: premia el recuerdo que contiene
                # todos los conceptos, no solo el que repite uno de ellos.
                score += 0.12 * coverage.get(str(node["id"]), 0.0)
                # Coincidencia de términos en el título (p. ej. "voz" en
                # "Arquitectura de voz") como desempate legible.
                title_key = normalize(str(node.get("title") or ""))
                title_hits = sum(1 for term in terms if term in title_key)
                if title_hits and terms:
                    score += 0.10 * min(1.0, title_hits / len(terms))
                # La sección («## Voz») pesa más que una mención de pasada en
                # un documento cuyo título no trata la consulta.
                _, _, heading_part = str(node.get("title") or "").partition(" · ")
                heading_key = normalize(heading_part) if heading_part else ""
                if heading_key and terms:
                    heading_hits = sum(1 for term in terms if term in heading_key)
                    if heading_hits:
                        score += min(0.27, 0.09 * heading_hits)
                age_days = max(0.0, (now - float(node.get("updated_at") or now)) / 86400.0)
                score += 0.06 * math.exp(-age_days / 45.0)
                score += 0.08 * float(node.get("confidence") or 0.0)
                score += 0.05 * float(node.get("importance") or 0.0)
                if query_vector and node.get("embedding"):
                    score += 0.28 * max(0.0, self._cosine(query_vector, node["embedding"]))
                node["score"] = round(score, 5)
                node["matched_by"] = matched.get(str(node["id"]), "fts")
                node.pop("embedding", None)
                output.append(node)
            output.sort(key=lambda item: (-float(item["score"]), -float(item.get("updated_at") or 0)))
            return output[:limit]

    def last_node(self, *, kind: str = "episode", project: str = "") -> dict[str, Any] | None:
        where = ["valid_to IS NULL", "kind=?"]
        params: list[Any] = [kind]
        if project:
            where.append("project=?")
            params.append(project)
        with self._lock:
            row = self._conn.execute(
                f"SELECT * FROM brain_nodes WHERE {' AND '.join(where)} ORDER BY updated_at DESC LIMIT 1",
                tuple(params),
            ).fetchone()
            return self._node_from_row(row) if row else None

    # -------------------------------------------------------------------- graph
    def graph(
        self,
        *,
        limit: int = 220,
        kind: str = "",
        project: str = "",
        min_confidence: float = 0.0,
        since: float = 0.0,
        search: str = "",
    ) -> dict[str, Any]:
        limit = max(1, min(int(limit), 500))
        with self._lock:
            if search:
                nodes = self.search(search, limit=limit, kind=kind, project=project, min_confidence=min_confidence)
            else:
                where = ["valid_to IS NULL"]
                params: list[Any] = []
                if kind:
                    where.append("kind=?")
                    params.append(kind)
                if project:
                    where.append("project=?")
                    params.append(project)
                if min_confidence > 0:
                    where.append("confidence>=?")
                    params.append(float(min_confidence))
                if since > 0:
                    where.append("updated_at>=?")
                    params.append(float(since))
                rows = self._conn.execute(
                    f"SELECT * FROM brain_nodes WHERE {' AND '.join(where)} "
                    "ORDER BY importance DESC, updated_at DESC LIMIT ?",
                    (*params, limit),
                ).fetchall()
                nodes = [self._node_from_row(row) for row in rows]
            for node in nodes:
                node.pop("embedding", None)
            ids = [str(node["id"]) for node in nodes]
            edges: list[dict[str, Any]] = []
            if ids:
                placeholders = ",".join("?" for _ in ids)
                rows = self._conn.execute(
                    f"SELECT * FROM brain_edges WHERE src IN ({placeholders}) AND dst IN ({placeholders}) "
                    "ORDER BY updated_at DESC LIMIT ?",
                    (*ids, *ids, limit * 4),
                ).fetchall()
                edges = [dict(row) for row in rows]
            return {
                "nodes": nodes,
                "edges": edges,
                "stats": {
                    "nodes": len(nodes),
                    "edges": len(edges),
                    "kinds": self._count_by("kind"),
                    "projects": self._count_by("project", exclude_empty=True),
                },
            }

    def _count_by(self, column: str, *, exclude_empty: bool = False) -> dict[str, int]:
        if column not in {"kind", "project", "source_type"}:
            return {}
        where = "WHERE valid_to IS NULL"
        if exclude_empty:
            where += f" AND {column} != ''"
        rows = self._conn.execute(
            f"SELECT {column} AS key, COUNT(*) AS n FROM brain_nodes {where} GROUP BY {column} ORDER BY n DESC LIMIT 80"
        ).fetchall()
        return {str(row["key"] or "sin clasificar"): int(row["n"]) for row in rows}

    # ----------------------------------------------------------------- timeline
    def timeline(self, *, limit: int = 80, project: str = "") -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 300))
        where = "WHERE valid_to IS NULL" if not project else "WHERE valid_to IS NULL AND project=?"
        params: tuple[Any, ...] = () if not project else (project,)
        with self._lock:
            nodes = [
                self._node_from_row(row)
                for row in self._conn.execute(
                    f"SELECT * FROM brain_nodes {where} ORDER BY updated_at DESC LIMIT ?",
                    (*params, limit),
                )
            ]
            for node in nodes:
                node.pop("embedding", None)
            events = [
                {**dict(row), "data": _loads(row["data"])}
                for row in self._conn.execute(
                    "SELECT * FROM brain_events ORDER BY ts DESC LIMIT ?",
                    (limit,),
                )
            ]
        combined = [
            {"type": "node", "ts": item["updated_at"], "node": item}
            for item in nodes
        ] + [
            {"type": "event", "ts": item["ts"], "event": item}
            for item in events
        ]
        combined.sort(key=lambda item: float(item.get("ts") or 0.0), reverse=True)
        return combined[:limit]

    # ----------------------------------------------------------------- projects
    def projects(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT project, COUNT(*) AS nodes, MAX(updated_at) AS updated_at, "
                "SUM(CASE WHEN kind='document' THEN 1 ELSE 0 END) AS documents, "
                "SUM(CASE WHEN kind='episode' THEN 1 ELSE 0 END) AS episodes "
                "FROM brain_nodes WHERE valid_to IS NULL AND project!='' GROUP BY project ORDER BY updated_at DESC LIMIT 100"
            ).fetchall()
            output = []
            for row in rows:
                item = dict(row)
                last = self._conn.execute(
                    "SELECT id,title,kind,updated_at FROM brain_nodes WHERE project=? AND valid_to IS NULL "
                    "ORDER BY updated_at DESC LIMIT 1",
                    (row["project"],),
                ).fetchone()
                item["latest"] = dict(last) if last else None
                output.append(item)
            return output

    # ------------------------------------------------------------------- metrics
    def metrics(self) -> dict[str, Any]:
        with self._lock:
            def count(table: str, where: str = "") -> int:
                try:
                    return int(self._conn.execute(f"SELECT COUNT(*) FROM {table} {where}").fetchone()[0])
                except Exception:
                    return 0
            return {
                "nodes": count("brain_nodes"),
                "active_nodes": count("brain_nodes", "WHERE valid_to IS NULL"),
                "edges": count("brain_edges"),
                "entities": count("brain_entities"),
                "versions": count("brain_versions"),
                "events": count("brain_events"),
                "sources": count("brain_sources"),
                "feedback": count("brain_feedback"),
                "fts_rows": count("brain_fts"),
                "fts_orphans": count(
                    "brain_fts",
                    "WHERE node_id NOT IN (SELECT id FROM brain_nodes)",
                ),
                "kinds": self._count_by("kind"),
                "projects": self._count_by("project", exclude_empty=True),
                "db_bytes": self.path.stat().st_size if self.path.exists() else 0,
                "db_path": str(self.path),
                "last_event": self.events(1)[0] if self.events(1) else None,
            }

    # ----------------------------------------------------------------- feedback
    def add_feedback(self, node_id: str, rating: int, comment: str = "", metadata: dict[str, Any] | None = None) -> dict[str, Any]:
        rating = 1 if int(rating) > 0 else -1 if int(rating) < 0 else 0
        with self._lock:
            node = self._conn.execute("SELECT id,confidence FROM brain_nodes WHERE id=?", (node_id,)).fetchone()
            if node is None:
                raise KeyError("Nodo no encontrado")
            feedback_id = new_id("bfb")
            self._conn.execute(
                "INSERT INTO brain_feedback(id,node_id,rating,comment,created_at,metadata) VALUES (?,?,?,?,?,?)",
                (feedback_id, node_id, rating, str(comment or "")[:2000], time.time(), _json(metadata)),
            )
            confidence = max(0.05, min(1.0, float(node["confidence"] or 0.7) + (0.05 if rating > 0 else -0.08 if rating < 0 else 0.0)))
            self._conn.execute("UPDATE brain_nodes SET confidence=?, updated_at=? WHERE id=?", (confidence, time.time(), node_id))
            self._conn.commit()
        self.add_event("brain.feedback", f"Feedback {rating:+d} en {node_id}", node_id=node_id)
        return {"id": feedback_id, "node_id": node_id, "rating": rating, "confidence": round(confidence, 4)}

    # -------------------------------------------------------------------- export
    def export(self, *, limit: int = 5000) -> dict[str, Any]:
        with self._lock:
            nodes = [self._node_from_row(row) for row in self._conn.execute(
                "SELECT * FROM brain_nodes ORDER BY updated_at DESC LIMIT ?", (max(1, min(limit, 20000)),)
            )]
            for node in nodes:
                node.pop("embedding", None)
            edges = [dict(row) for row in self._conn.execute(
                "SELECT * FROM brain_edges ORDER BY updated_at DESC LIMIT ?", (max(1, min(limit * 3, 60000)),)
            )]
            sources = self.list_sources(limit=1000)
        return {"version": 1, "exported_at": time.time(), "nodes": nodes, "edges": edges, "sources": sources}

    def backup(self, directory: Path | str) -> dict[str, Any]:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"brain-{time.strftime('%Y%m%d-%H%M%S')}.db"
        with self._lock:
            destination = sqlite3.connect(str(target))
            try:
                self._conn.backup(destination)
            finally:
                destination.close()
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        return {"ok": True, "path": str(target), "sha256": digest, "bytes": target.stat().st_size}

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.commit()
                self._conn.close()
            except Exception:
                pass
