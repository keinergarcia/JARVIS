"""Human approval broker with a durable queue.

The model never confirms its own destructive action. A tool call creates an
approval row, publishes an event, and blocks (with a deadline) until a person
approves or denies it from the dashboard, CLI or MCP client. Timeouts deny.

Rows live in the same SQLite database as the rest of JARVIS, so a restart does
not lose a pending decision; ``expire()`` closes stale ones.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from ..config import DATA_DIR, ensure_dirs
from ..events import Event
from ..util import new_id, safe_json

SCHEMA = """
CREATE TABLE IF NOT EXISTS approvals (
    id TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    tool TEXT NOT NULL,
    args TEXT NOT NULL DEFAULT '{}',
    risk TEXT NOT NULL DEFAULT 'ask',
    reason TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    requested_by TEXT NOT NULL DEFAULT 'agent',
    decided_by TEXT,
    decided_ts REAL,
    expires_ts REAL NOT NULL,
    result TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_approvals_status ON approvals(status, ts DESC);
"""


@dataclass(frozen=True, slots=True)
class ApprovalTicket:
    id: str
    tool: str
    risk: str
    created_ts: float
    expires_ts: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "tool": self.tool,
            "risk": self.risk,
            "created_ts": self.created_ts,
            "expires_ts": self.expires_ts,
        }


class ApprovalBroker:
    def __init__(
        self,
        path: Path | str | None = None,
        *,
        bus: Any | None = None,
        default_timeout: float = 120.0,
        poll_seconds: float = 0.1,
        auto_decide: bool | Callable[[str, dict[str, Any]], bool] | None = None,
    ) -> None:
        ensure_dirs()
        self.path = Path(path) if path else DATA_DIR / "jarvis.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.bus = bus
        self.default_timeout = max(1.0, float(default_timeout))
        self.poll_seconds = max(0.02, float(poll_seconds))
        self.auto_decide = auto_decide
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=15)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    # ------------------------------------------------------------------ events
    def _publish(self, type_: str, summary: str, data: dict[str, Any], severity: str = "info") -> None:
        if self.bus is None:
            return
        try:
            self.bus.publish(Event(type=type_, summary=summary, severity=severity, data=data))
        except Exception:
            pass

    # ------------------------------------------------------------------ writes
    def request(
        self,
        tool: str,
        args: dict[str, Any] | None = None,
        *,
        risk: str = "ask",
        reason: str = "",
        requested_by: str = "agent",
        timeout: float | None = None,
    ) -> ApprovalTicket:
        self.expire()
        now = time.time()
        ttl = self.default_timeout if timeout is None else max(1.0, float(timeout))
        ticket = ApprovalTicket(
            id=new_id("apr"),
            tool=tool,
            risk=risk,
            created_ts=now,
            expires_ts=now + ttl,
        )
        payload = safe_json(args or {})
        auto: bool | None = None
        if self.auto_decide is not None:
            auto = (
                bool(self.auto_decide)
                if isinstance(self.auto_decide, bool)
                else bool(self.auto_decide(tool, payload))
            )
        status = "pending" if auto is None else ("approved" if auto else "denied")
        decided_by = None if auto is None else "auto"
        decided_ts = None if auto is None else now
        with self._lock:
            self._conn.execute(
                "INSERT INTO approvals(id, ts, tool, args, risk, reason, status, requested_by, "
                "decided_by, decided_ts, expires_ts, result) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    ticket.id,
                    now,
                    tool,
                    json.dumps(payload, ensure_ascii=False),
                    risk,
                    reason,
                    status,
                    requested_by,
                    decided_by,
                    decided_ts,
                    ticket.expires_ts,
                    "{}",
                ),
            )
            self._conn.commit()
        self._publish(
            "approval.requested",
            f"Aprobación solicitada: {tool}",
            {**ticket.to_dict(), "args": payload, "reason": reason, "status": status},
        )
        return ticket

    def decide(
        self,
        approval_id: str,
        approved: bool,
        *,
        by: str = "user",
        result: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        now = time.time()
        status = "approved" if approved else "denied"
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM approvals WHERE id = ?", (approval_id,)
            ).fetchone()
            if row is None:
                return None
            if row["status"] != "pending":
                return self._row(row)
            self._conn.execute(
                "UPDATE approvals SET status=?, decided_by=?, decided_ts=?, result=? WHERE id=?",
                (
                    status,
                    by,
                    now,
                    json.dumps(safe_json(result or {}), ensure_ascii=False),
                    approval_id,
                ),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM approvals WHERE id = ?", (approval_id,)
            ).fetchone()
        record = self._row(row)
        self._publish(
            "approval.resolved",
            f"Aprobación {'concedida' if approved else 'denegada'}: {record['tool']}",
            record,
            severity="info" if approved else "warning",
        )
        return record

    def expire(self) -> int:
        now = time.time()
        with self._lock:
            cursor = self._conn.execute(
                "UPDATE approvals SET status='denied', decided_by='timeout', decided_ts=?, "
                "result=? WHERE status='pending' AND expires_ts <= ?",
                (
                    now,
                    json.dumps({"reason": "timeout"}),
                    now,
                ),
            )
            self._conn.commit()
            return int(cursor.rowcount or 0)

    # ------------------------------------------------------------------ reads
    @staticmethod
    def _row(row: sqlite3.Row) -> dict[str, Any]:
        try:
            args = json.loads(row["args"] or "{}")
        except json.JSONDecodeError:
            args = {}
        try:
            result = json.loads(row["result"] or "{}")
        except json.JSONDecodeError:
            result = {}
        return {
            "id": row["id"],
            "ts": row["ts"],
            "tool": row["tool"],
            "args": args,
            "risk": row["risk"],
            "reason": row["reason"],
            "status": row["status"],
            "requested_by": row["requested_by"],
            "decided_by": row["decided_by"],
            "decided_ts": row["decided_ts"],
            "expires_ts": row["expires_ts"],
            "result": result,
        }

    def get(self, approval_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM approvals WHERE id = ?", (approval_id,)
            ).fetchone()
        return self._row(row) if row else None

    def pending(self, limit: int = 50) -> list[dict[str, Any]]:
        self.expire()
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM approvals WHERE status='pending' ORDER BY ts ASC LIMIT ?",
                (max(1, min(limit, 200)),),
            ).fetchall()
        return [self._row(row) for row in rows]

    def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM approvals ORDER BY ts DESC LIMIT ?",
                (max(1, min(limit, 200)),),
            ).fetchall()
        return [self._row(row) for row in rows]

    def wait(self, approval_id: str, timeout: float | None = None) -> tuple[bool, str]:
        """Block until the ticket is decided, denied by timeout, or disappears."""
        deadline = time.time() + (self.default_timeout if timeout is None else max(0.0, timeout))
        while True:
            record = self.get(approval_id)
            if record is None:
                return False, "not_found"
            status = record["status"]
            if status == "approved":
                return True, record.get("decided_by") or "user"
            if status == "denied":
                return False, record.get("decided_by") or "denied"
            if time.time() >= deadline:
                self.decide(approval_id, False, by="timeout", result={"reason": "timeout"})
                return False, "timeout"
            time.sleep(self.poll_seconds)

    def stats(self) -> dict[str, Any]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT status, COUNT(*) AS n FROM approvals GROUP BY status"
            ).fetchall()
        return {row["status"]: int(row["n"]) for row in rows}

    def close(self) -> None:
        with self._lock:
            self._conn.close()
