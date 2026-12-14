from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterable

from ..config import DATA_DIR, ensure_dirs
from ..util import new_id, safe_json, truncate


SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS events (
    id TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    type TEXT NOT NULL,
    severity TEXT NOT NULL DEFAULT 'info',
    summary TEXT NOT NULL,
    data TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts DESC);
CREATE INDEX IF NOT EXISTS idx_events_type ON events(type, ts DESC);

CREATE VIRTUAL TABLE IF NOT EXISTS events_fts USING fts5(
    event_id UNINDEXED, summary, detail, tokenize='unicode61 remove_diacritics 2'
);

CREATE TABLE IF NOT EXISTS frames (
    id TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    monitor_index INTEGER NOT NULL,
    width INTEGER NOT NULL,
    height INTEGER NOT NULL,
    change_score REAL NOT NULL DEFAULT 0,
    window_title TEXT,
    process TEXT,
    jpeg BLOB NOT NULL,
    thumb BLOB,
    sha256 TEXT
);
CREATE INDEX IF NOT EXISTS idx_frames_ts ON frames(ts DESC);
CREATE INDEX IF NOT EXISTS idx_frames_monitor ON frames(monitor_index, ts DESC);

CREATE TABLE IF NOT EXISTS ocr (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    frame_id TEXT,
    ts REAL NOT NULL,
    monitor_index INTEGER NOT NULL,
    text TEXT NOT NULL,
    engine TEXT NOT NULL,
    language TEXT
);
CREATE INDEX IF NOT EXISTS idx_ocr_ts ON ocr(ts DESC);
CREATE INDEX IF NOT EXISTS idx_ocr_monitor ON ocr(monitor_index, ts DESC);

CREATE TABLE IF NOT EXISTS analyses (
    id TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    frame_id TEXT,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt TEXT,
    result TEXT NOT NULL,
    latency_ms INTEGER NOT NULL DEFAULT 0,
    cloud INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_analyses_ts ON analyses(ts DESC);

CREATE TABLE IF NOT EXISTS voice_turns (
    id TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    role TEXT NOT NULL,
    text TEXT NOT NULL,
    provider TEXT,
    model TEXT,
    meta TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_voice_ts ON voice_turns(ts DESC);

CREATE TABLE IF NOT EXISTS actions (
    id TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    action TEXT NOT NULL,
    params TEXT NOT NULL,
    status TEXT NOT NULL,
    requested_by TEXT NOT NULL,
    expires_ts REAL NOT NULL,
    decided_ts REAL,
    result TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_actions_status ON actions(status, ts DESC);
"""


class MemoryStore:
    def __init__(self, path: Path | str | None = None) -> None:
        ensure_dirs()
        self.path = Path(path) if path else DATA_DIR / "jarvis.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=15)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()
        self._fts = True

    # ------------------------------------------------------------------ events
    def add_event(self, event: dict[str, Any]) -> None:
        event = safe_json(event)
        summary = truncate(str(event.get("summary", "")), 1200)
        detail = truncate(json.dumps(event.get("data", {}), ensure_ascii=False), 8000)
        with self._lock:
            try:
                self._conn.execute(
                    "INSERT OR REPLACE INTO events(id, ts, type, severity, summary, data) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        event["id"],
                        float(event["ts"]),
                        str(event.get("type", "unknown")),
                        str(event.get("severity", "info")),
                        summary,
                        json.dumps(event.get("data", {}), ensure_ascii=False),
                    ),
                )
                if self._fts:
                    self._conn.execute(
                        "INSERT INTO events_fts(event_id, summary, detail) VALUES (?, ?, ?)",
                        (event["id"], summary, detail),
                    )
                self._conn.commit()
            except sqlite3.Error:
                self._conn.rollback()
                # An FTS failure must never drop the primary event.
                try:
                    self._conn.execute(
                        "INSERT OR REPLACE INTO events(id, ts, type, severity, summary, data) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (
                            event["id"],
                            float(event["ts"]),
                            str(event.get("type", "unknown")),
                            str(event.get("severity", "info")),
                            summary,
                            json.dumps(event.get("data", {}), ensure_ascii=False),
                        ),
                    )
                    self._conn.commit()
                except sqlite3.Error:
                    self._conn.rollback()
                self._fts = False

    def recent_events(
        self,
        limit: int = 50,
        since: float | None = None,
        type_prefix: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses = []
        params: list[Any] = []
        if since is not None:
            clauses.append("ts >= ?")
            params.append(since)
        if type_prefix:
            clauses.append("type LIKE ?")
            params.append(type_prefix.replace("%", "") + "%")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(limit, 500)))
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM events {where} ORDER BY ts DESC LIMIT ?", params
            ).fetchall()
        return [self._event_row(row) for row in rows]

    @staticmethod
    def _event_row(row: sqlite3.Row) -> dict[str, Any]:
        try:
            data = json.loads(row["data"] or "{}")
        except json.JSONDecodeError:
            data = {}
        return {
            "id": row["id"],
            "ts": row["ts"],
            "type": row["type"],
            "severity": row["severity"],
            "summary": row["summary"],
            "data": data,
        }

    # ------------------------------------------------------------------ frames
    def add_frame(
        self,
        *,
        frame_id: str,
        ts: float,
        monitor_index: int,
        width: int,
        height: int,
        change_score: float,
        window_title: str | None,
        process: str | None,
        jpeg: bytes,
        thumbnail: bytes | None,
        sha256: str,
        max_frames: int,
    ) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO frames(id, ts, monitor_index, width, height, change_score, "
                "window_title, process, jpeg, thumb, sha256) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    frame_id,
                    ts,
                    monitor_index,
                    width,
                    height,
                    change_score,
                    window_title,
                    process,
                    jpeg,
                    thumbnail,
                    sha256,
                ),
            )
            self._conn.commit()
            self._prune_frames_locked(max_frames)

    def _prune_frames_locked(self, max_frames: int) -> None:
        count = self._conn.execute("SELECT COUNT(*) FROM frames").fetchone()[0]
        if count <= max_frames:
            return
        extra = count - max_frames
        self._conn.execute(
            "DELETE FROM frames WHERE id IN (SELECT id FROM frames ORDER BY ts ASC LIMIT ?)",
            (extra,),
        )
        self._conn.commit()

    def latest_frame_row(self, monitor_index: int | None = None) -> dict[str, Any] | None:
        query = "SELECT * FROM frames"
        params: list[Any] = []
        if monitor_index is not None:
            query += " WHERE monitor_index = ?"
            params.append(monitor_index)
        query += " ORDER BY ts DESC LIMIT 1"
        with self._lock:
            row = self._conn.execute(query, params).fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "ts": row["ts"],
            "monitor_index": row["monitor_index"],
            "width": row["width"],
            "height": row["height"],
            "change_score": row["change_score"],
            "window_title": row["window_title"],
            "process": row["process"],
            "sha256": row["sha256"],
        }

    def get_frame(self, frame_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM frames WHERE id = ?", (frame_id,)).fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "ts": row["ts"],
            "monitor_index": row["monitor_index"],
            "width": row["width"],
            "height": row["height"],
            "jpeg": bytes(row["jpeg"]),
            "thumb": bytes(row["thumb"]) if row["thumb"] else None,
            "window_title": row["window_title"],
            "process": row["process"],
        }

    # --------------------------------------------------------------------- ocr
    def add_ocr(
        self,
        *,
        frame_id: str | None,
        ts: float,
        monitor_index: int,
        text: str,
        engine: str,
        language: str | None,
    ) -> None:
        if not text or not text.strip():
            return
        with self._lock:
            self._conn.execute(
                "INSERT INTO ocr(frame_id, ts, monitor_index, text, engine, language) "
                "VALUES (?,?,?,?,?,?)",
                (frame_id, ts, monitor_index, text.strip(), engine, language),
            )
            self._conn.commit()

    def latest_ocr(self, monitor_index: int | None = None, max_age: float | None = None) -> dict[str, Any] | None:
        query = "SELECT * FROM ocr"
        clauses: list[str] = []
        params: list[Any] = []
        if monitor_index is not None:
            clauses.append("monitor_index = ?")
            params.append(monitor_index)
        if max_age is not None:
            clauses.append("ts >= ?")
            params.append(time.time() - max_age)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY ts DESC LIMIT 1"
        with self._lock:
            row = self._conn.execute(query, params).fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "frame_id": row["frame_id"],
            "ts": row["ts"],
            "monitor_index": row["monitor_index"],
            "text": row["text"],
            "engine": row["engine"],
            "language": row["language"],
        }

    def recent_ocr_text(self, limit: int = 5, max_chars: int = 4000) -> str:
        with self._lock:
            rows = self._conn.execute(
                "SELECT ts, monitor_index, text FROM ocr ORDER BY ts DESC LIMIT ?", (limit,)
            ).fetchall()
        pieces = []
        for row in rows:
            pieces.append(f"[{time.strftime('%H:%M:%S', time.localtime(row['ts']))} monitor {row['monitor_index']}]\n{row['text']}")
        return truncate("\n\n".join(pieces), max_chars)

    # ---------------------------------------------------------------- analyses
    def add_analysis(
        self,
        *,
        frame_id: str | None,
        provider: str,
        model: str,
        prompt: str,
        result: str,
        latency_ms: int,
        cloud: bool,
    ) -> str:
        analysis_id = new_id("ana")
        with self._lock:
            self._conn.execute(
                "INSERT INTO analyses(id, ts, frame_id, provider, model, prompt, result, latency_ms, cloud) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    analysis_id,
                    time.time(),
                    frame_id,
                    provider,
                    model,
                    truncate(prompt, 4000),
                    result,
                    latency_ms,
                    1 if cloud else 0,
                ),
            )
            self._conn.commit()
        return analysis_id

    def latest_analysis(self, max_age: float | None = None, monitor_index: int | None = None) -> dict[str, Any] | None:
        clauses: list[str] = []
        params: list[Any] = []
        if max_age is not None:
            clauses.append("a.ts >= ?")
            params.append(time.time() - max_age)
        if monitor_index is not None:
            clauses.append("f.monitor_index = ?")
            params.append(monitor_index)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            row = self._conn.execute(
                "SELECT a.*, f.monitor_index FROM analyses a LEFT JOIN frames f ON f.id = a.frame_id "
                f"{where} ORDER BY a.ts DESC LIMIT 1",
                params,
            ).fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "ts": row["ts"],
            "frame_id": row["frame_id"],
            "provider": row["provider"],
            "model": row["model"],
            "result": row["result"],
            "latency_ms": row["latency_ms"],
            "cloud": bool(row["cloud"]),
            "monitor_index": row["monitor_index"],
        }

    # ------------------------------------------------------------------- voice
    def add_voice_turn(
        self,
        role: str,
        text: str,
        provider: str | None = None,
        model: str | None = None,
        meta: dict[str, Any] | None = None,
        *,
        log_text: bool = True,
    ) -> str:
        turn_id = new_id("vt")
        stored_text = text if log_text else "[texto no registrado por privacidad]"
        with self._lock:
            self._conn.execute(
                "INSERT INTO voice_turns(id, ts, role, text, provider, model, meta) VALUES (?,?,?,?,?,?,?)",
                (
                    turn_id,
                    time.time(),
                    role,
                    stored_text,
                    provider,
                    model,
                    json.dumps(safe_json(meta or {}), ensure_ascii=False),
                ),
            )
            self._conn.commit()
        return turn_id

    def recent_voice_turns(self, limit: int = 8) -> list[dict[str, Any]]:
        # Las pruebas automáticas han llegado a escribir turnos falsos en esta
        # base de datos. Nunca deben entrar en el contexto conversacional.
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM voice_turns "
                "WHERE COALESCE(provider, '') != 'fake' "
                "AND COALESCE(model, '') NOT LIKE 'fake%' "
                "ORDER BY ts DESC LIMIT ?",
                (limit,),
            ).fetchall()
        output = []
        for row in reversed(rows):
            output.append(
                {
                    "id": row["id"],
                    "ts": row["ts"],
                    "role": row["role"],
                    "text": row["text"],
                    "provider": row["provider"],
                    "model": row["model"],
                }
            )
        return output

    # ----------------------------------------------------------------- actions
    def create_action(
        self,
        action: str,
        params: dict[str, Any],
        requested_by: str,
        ttl_seconds: int,
    ) -> dict[str, Any]:
        action_id = new_id("act")
        created = time.time()
        expires = created + ttl_seconds
        with self._lock:
            self._conn.execute(
                "INSERT INTO actions(id, ts, action, params, status, requested_by, expires_ts, result) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (
                    action_id,
                    created,
                    action,
                    json.dumps(safe_json(params), ensure_ascii=False),
                    "pending",
                    requested_by,
                    expires,
                    "{}",
                ),
            )
            self._conn.commit()
        return {
            "id": action_id,
            "action": action,
            "params": safe_json(params),
            "status": "pending",
            "created_ts": created,
            "expires_ts": expires,
            "requested_by": requested_by,
            "result": {},
        }

    def get_action(self, action_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM actions WHERE id = ?", (action_id,)).fetchone()
        return self._action_row(row) if row else None

    @staticmethod
    def _action_row(row: sqlite3.Row) -> dict[str, Any]:
        try:
            params = json.loads(row["params"] or "{}")
        except json.JSONDecodeError:
            params = {}
        try:
            result = json.loads(row["result"] or "{}")
        except json.JSONDecodeError:
            result = {}
        return {
            "id": row["id"],
            "action": row["action"],
            "params": params,
            "status": row["status"],
            "created_ts": row["ts"],
            "expires_ts": row["expires_ts"],
            "requested_by": row["requested_by"],
            "result": result,
        }

    def pending_actions(self) -> list[dict[str, Any]]:
        self.expire_actions()
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM actions WHERE status = 'pending' ORDER BY ts ASC"
            ).fetchall()
        return [self._action_row(row) for row in rows]

    def decide_action(self, action_id: str, status: str) -> dict[str, Any] | None:
        if status not in {"approved", "denied", "executed", "error", "expired", "cancelled"}:
            raise ValueError(f"Invalid action status: {status}")
        now = time.time()
        with self._lock:
            row = self._conn.execute("SELECT * FROM actions WHERE id = ?", (action_id,)).fetchone()
            if not row:
                return None
            if row["status"] != "pending" or float(row["expires_ts"]) < now:
                return self._action_row(row)
            self._conn.execute(
                "UPDATE actions SET status = ?, decided_ts = ? WHERE id = ?",
                (status, now, action_id),
            )
            self._conn.commit()
        return self.get_action(action_id)

    def set_action_result(self, action_id: str, status: str, result: dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE actions SET status = ?, result = ?, decided_ts = ? WHERE id = ?",
                (status, json.dumps(safe_json(result), ensure_ascii=False), time.time(), action_id),
            )
            self._conn.commit()

    def expire_actions(self) -> int:
        now = time.time()
        with self._lock:
            cursor = self._conn.execute(
                "UPDATE actions SET status = 'expired', decided_ts = ? "
                "WHERE status = 'pending' AND expires_ts < ?",
                (now, now),
            )
            self._conn.commit()
            return int(cursor.rowcount or 0)

    # ----------------------------------------------------------------- history
    def search_visual(self, query: str, since: float | None = None, limit: int = 20) -> list[dict[str, Any]]:
        limit = max(1, min(limit, 100))
        results: list[dict[str, Any]] = []
        terms = re.findall(r"[\wÁÉÍÓÚÜÑáéíóúüñ]+", query or "", re.UNICODE)[:10]
        if not terms:
            return []
        fts_query = " AND ".join(f'"{term}"*' for term in terms)
        with self._lock:
            try:
                params: list[Any] = [fts_query]
                sql = (
                    "SELECT e.* FROM events_fts f JOIN events e ON e.id = f.event_id "
                    "WHERE events_fts MATCH ?"
                )
                if since is not None:
                    sql += " AND e.ts >= ?"
                    params.append(since)
                sql += " ORDER BY e.ts DESC LIMIT ?"
                params.append(limit)
                rows = self._conn.execute(sql, params).fetchall()
                results.extend(self._event_row(row) | {"kind": "event"} for row in rows)
            except sqlite3.Error:
                like = f"%{query}%"
                params = [like]
                sql = "SELECT * FROM events WHERE (summary LIKE ? OR data LIKE ?)"
                params.append(like)
                if since is not None:
                    sql += " AND ts >= ?"
                    params.append(since)
                sql += " ORDER BY ts DESC LIMIT ?"
                params.append(limit)
                rows = self._conn.execute(sql, params).fetchall()
                results.extend(self._event_row(row) | {"kind": "event"} for row in rows)

            clauses = ["(" + " OR ".join(["text LIKE ?"] * len(terms)) + ")"]
            params = [f"%{term}%" for term in terms]
            if since is not None:
                clauses.append("ts >= ?")
                params.append(since)
            params.append(limit)
            rows = self._conn.execute(
                f"SELECT * FROM ocr WHERE {' AND '.join(clauses)} ORDER BY ts DESC LIMIT ?", params
            ).fetchall()
            results.extend(
                {
                    "kind": "ocr",
                    "id": row["id"],
                    "ts": row["ts"],
                    "monitor_index": row["monitor_index"],
                    "summary": truncate(row["text"], 500),
                    "frame_id": row["frame_id"],
                }
                for row in rows
            )
        results.sort(key=lambda item: item.get("ts", 0), reverse=True)
        return results[:limit]

    def history_for_context(self, seconds: float = 600, limit: int = 12) -> list[dict[str, Any]]:
        return self.recent_events(limit=limit, since=time.time() - seconds)

    def purge(self, retention_days: int, max_frames: int) -> dict[str, int]:
        cutoff = time.time() - retention_days * 86400
        deleted = {"events": 0, "frames": 0, "ocr": 0, "analyses": 0, "voice_turns": 0}
        with self._lock:
            try:
                old_ids = [
                    row[0]
                    for row in self._conn.execute("SELECT id FROM events WHERE ts < ?", (cutoff,)).fetchall()
                ]
                if old_ids:
                    placeholders = ",".join("?" for _ in old_ids)
                    self._conn.execute(
                        f"DELETE FROM events_fts WHERE event_id IN ({placeholders})", old_ids
                    )
                cursor = self._conn.execute("DELETE FROM events WHERE ts < ?", (cutoff,))
                deleted["events"] = int(cursor.rowcount or 0)
                cursor = self._conn.execute("DELETE FROM frames WHERE ts < ?", (cutoff,))
                deleted["frames"] = int(cursor.rowcount or 0)
                cursor = self._conn.execute("DELETE FROM ocr WHERE ts < ?", (cutoff,))
                deleted["ocr"] = int(cursor.rowcount or 0)
                cursor = self._conn.execute("DELETE FROM analyses WHERE ts < ?", (cutoff,))
                deleted["analyses"] = int(cursor.rowcount or 0)
                cursor = self._conn.execute("DELETE FROM voice_turns WHERE ts < ?", (cutoff,))
                deleted["voice_turns"] = int(cursor.rowcount or 0)
                self._conn.commit()
                self._prune_frames_locked(max_frames)
            except sqlite3.Error:
                self._conn.rollback()
        return deleted

    def stats(self) -> dict[str, Any]:
        with self._lock:
            counts = {}
            for table in ("events", "frames", "ocr", "analyses", "voice_turns", "actions"):
                counts[table] = self._conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            size = self.path.stat().st_size if self.path.exists() else 0
            for suffix in ("-wal", "-shm"):
                extra = Path(str(self.path) + suffix)
                if extra.exists():
                    size += extra.stat().st_size
        return {"counts": counts, "db_bytes": size, "path": str(self.path)}

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.commit()
                self._conn.close()
            except sqlite3.Error:
                pass
