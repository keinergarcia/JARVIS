"""SQLite storage for agents, runs, messages and routines."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ..config import DATA_DIR, ensure_dirs
from ..util import new_id, safe_json, truncate
from .models import AgentProfile, AgentRoutine, AgentRun, new_agent_id, new_routine_id, new_run_id

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;

CREATE TABLE IF NOT EXISTS agents (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT '',
    instructions TEXT NOT NULL DEFAULT '',
    tools TEXT NOT NULL DEFAULT '[]',
    model TEXT NOT NULL DEFAULT '',
    budget TEXT NOT NULL DEFAULT '{}',
    permissions TEXT NOT NULL DEFAULT '{}',
    memory_scope TEXT NOT NULL DEFAULT '',
    schedule TEXT NOT NULL DEFAULT '{}',
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_agents_name ON agents(name COLLATE NOCASE);

CREATE TABLE IF NOT EXISTS agent_runs (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    prompt TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'running',
    result TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    steps INTEGER NOT NULL DEFAULT 0,
    started_at REAL NOT NULL,
    finished_at REAL,
    budget TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_agent_runs ON agent_runs(agent_id, started_at DESC);

CREATE TABLE IF NOT EXISTS agent_messages (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    ts REAL NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL DEFAULT '',
    tool TEXT NOT NULL DEFAULT '',
    args TEXT NOT NULL DEFAULT '{}',
    result TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_agent_messages ON agent_messages(run_id, ts ASC);

CREATE TABLE IF NOT EXISTS agent_routines (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    name TEXT NOT NULL,
    prompt TEXT NOT NULL,
    every_seconds INTEGER,
    at_time TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    last_run REAL,
    next_run REAL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_routines ON agent_routines(enabled, next_run);
"""


class AgentStore:
    def __init__(self, path: Path | str | None = None) -> None:
        ensure_dirs()
        self.path = Path(path) if path else DATA_DIR / "jarvis.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=20)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    # ------------------------------------------------------------------ agents
    def upsert_agent(
        self,
        *,
        name: str,
        role: str = "",
        instructions: str = "",
        tools: list[str] | None = None,
        model: str = "",
        budget: dict[str, Any] | None = None,
        permissions: dict[str, Any] | None = None,
        memory_scope: str = "",
        schedule: dict[str, Any] | None = None,
        enabled: bool = True,
        agent_id: str | None = None,
    ) -> AgentProfile:
        now = time.time()
        existing = self.get_agent_by_name(name)
        if existing is not None:
            agent_id = existing.id
        agent_id = agent_id or new_agent_id()
        with self._lock:
            self._conn.execute(
                "INSERT INTO agents(id, name, role, instructions, tools, model, budget, permissions, "
                "memory_scope, schedule, enabled, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET name=excluded.name, role=excluded.role, "
                "instructions=excluded.instructions, tools=excluded.tools, model=excluded.model, "
                "budget=excluded.budget, permissions=excluded.permissions, "
                "memory_scope=excluded.memory_scope, schedule=excluded.schedule, "
                "enabled=excluded.enabled, updated_at=excluded.updated_at",
                (
                    agent_id,
                    name,
                    role,
                    instructions,
                    json.dumps(tools or [], ensure_ascii=False),
                    model,
                    json.dumps(safe_json(budget or {}), ensure_ascii=False),
                    json.dumps(safe_json(permissions or {}), ensure_ascii=False),
                    memory_scope,
                    json.dumps(safe_json(schedule or {}), ensure_ascii=False),
                    1 if enabled else 0,
                    existing.created_at if existing else now,
                    now,
                ),
            )
            self._conn.commit()
        return self.get_agent(agent_id)  # type: ignore[return-value]

    def get_agent(self, agent_id: str) -> AgentProfile | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM agents WHERE id=?", (agent_id,)).fetchone()
        return AgentProfile.from_row(row) if row else None

    def get_agent_by_name(self, name: str) -> AgentProfile | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM agents WHERE name = ? COLLATE NOCASE", (name,)
            ).fetchone()
        return AgentProfile.from_row(row) if row else None

    def list_agents(self, *, enabled: bool | None = None) -> list[AgentProfile]:
        where = ""
        params: list[Any] = []
        if enabled is not None:
            where = "WHERE enabled = ?"
            params.append(1 if enabled else 0)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM agents {where} ORDER BY created_at ASC", params
            ).fetchall()
        return [AgentProfile.from_row(row) for row in rows]

    def delete_agent(self, agent_id: str) -> bool:
        with self._lock:
            cursor = self._conn.execute("DELETE FROM agents WHERE id=?", (agent_id,))
            self._conn.commit()
        return bool(cursor.rowcount)

    # ------------------------------------------------------------------ runs
    def create_run(self, agent_id: str, prompt: str, budget: dict[str, Any] | None = None) -> AgentRun:
        run = AgentRun(
            id=new_run_id(),
            agent_id=agent_id,
            prompt=prompt,
            budget=budget or {},
        )
        with self._lock:
            self._conn.execute(
                "INSERT INTO agent_runs(id, agent_id, prompt, status, started_at, budget) "
                "VALUES (?,?,?,?,?,?)",
                (
                    run.id,
                    run.agent_id,
                    run.prompt,
                    run.status,
                    run.started_at,
                    json.dumps(safe_json(run.budget), ensure_ascii=False),
                ),
            )
            self._conn.commit()
        return run

    def finish_run(
        self,
        run_id: str,
        *,
        status: str,
        result: str = "",
        error: str = "",
        steps: int = 0,
    ) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE agent_runs SET status=?, result=?, error=?, steps=?, finished_at=? WHERE id=?",
                (status, truncate(result, 30000), truncate(error, 4000), steps, time.time(), run_id),
            )
            self._conn.commit()

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM agent_runs WHERE id=?", (run_id,)).fetchone()
        return dict(row) if row else None

    def list_runs(self, agent_id: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
        where = ""
        params: list[Any] = []
        if agent_id:
            where = "WHERE agent_id = ?"
            params.append(agent_id)
        params.append(max(1, min(int(limit), 200)))
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM agent_runs {where} ORDER BY started_at DESC LIMIT ?", params
            ).fetchall()
        return [dict(row) for row in rows]

    def add_message(
        self,
        run_id: str,
        *,
        role: str,
        content: str = "",
        tool: str = "",
        args: dict[str, Any] | None = None,
        result: str = "",
    ) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO agent_messages(id, run_id, ts, role, content, tool, args, result) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (
                    new_id("msg"),
                    run_id,
                    time.time(),
                    role,
                    truncate(content, 12000),
                    tool,
                    json.dumps(safe_json(args or {}), ensure_ascii=False),
                    truncate(result, 12000),
                ),
            )
            self._conn.commit()

    def messages(self, run_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM agent_messages WHERE run_id=? ORDER BY ts ASC", (run_id,)
            ).fetchall()
        result = []
        for row in rows:
            try:
                args = json.loads(row["args"] or "{}")
            except json.JSONDecodeError:
                args = {}
            result.append(
                {
                    "id": row["id"],
                    "ts": row["ts"],
                    "role": row["role"],
                    "content": row["content"],
                    "tool": row["tool"],
                    "args": args,
                    "result": row["result"],
                }
            )
        return result

    # ------------------------------------------------------------------ routines
    @staticmethod
    def _initial_next_run(
        every_seconds: int | None,
        at_time: str,
        now: float,
    ) -> float:
        if every_seconds and every_seconds > 0:
            return now + int(every_seconds)
        if at_time:
            try:
                hour, minute = [int(part) for part in at_time.split(":", 1)]
                current = datetime.fromtimestamp(now)
                target = current.replace(hour=hour, minute=minute, second=0, microsecond=0)
                if target.timestamp() <= now:
                    target += timedelta(days=1)
                return target.timestamp()
            except (ValueError, TypeError, OSError, OverflowError):
                pass
        return now + 3600

    def add_routine(
        self,
        agent_id: str,
        name: str,
        prompt: str,
        *,
        every_seconds: int | None = None,
        at_time: str = "",
        enabled: bool = True,
    ) -> AgentRoutine:
        routine = AgentRoutine(
            id=new_routine_id(),
            agent_id=agent_id,
            name=name,
            prompt=prompt,
            every_seconds=every_seconds,
            at_time=at_time,
            enabled=enabled,
            next_run=self._initial_next_run(every_seconds, at_time, time.time()),
        )
        with self._lock:
            self._conn.execute(
                "INSERT INTO agent_routines(id, agent_id, name, prompt, every_seconds, at_time, "
                "enabled, next_run, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    routine.id,
                    routine.agent_id,
                    routine.name,
                    routine.prompt,
                    routine.every_seconds,
                    routine.at_time,
                    1 if routine.enabled else 0,
                    routine.next_run,
                    routine.created_at,
                ),
            )
            self._conn.commit()
        return routine

    def list_routines(self, *, enabled: bool | None = None) -> list[AgentRoutine]:
        where = ""
        params: list[Any] = []
        if enabled is not None:
            where = "WHERE enabled = ?"
            params.append(1 if enabled else 0)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM agent_routines {where} ORDER BY created_at ASC", params
            ).fetchall()
        return [self._routine_row(row) for row in rows]

    def due_routines(self, now: float | None = None) -> list[AgentRoutine]:
        now = time.time() if now is None else now
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM agent_routines WHERE enabled=1 AND next_run IS NOT NULL AND next_run <= ?",
                (now,),
            ).fetchall()
        return [self._routine_row(row) for row in rows]

    @staticmethod
    def _routine_row(row: sqlite3.Row) -> AgentRoutine:
        return AgentRoutine(
            id=row["id"],
            agent_id=row["agent_id"],
            name=row["name"],
            prompt=row["prompt"],
            every_seconds=row["every_seconds"],
            at_time=row["at_time"] or "",
            enabled=bool(row["enabled"]),
            last_run=row["last_run"],
            next_run=row["next_run"],
            created_at=float(row["created_at"]),
        )

    def mark_routine_run(self, routine_id: str, *, next_run: float | None) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE agent_routines SET last_run=?, next_run=? WHERE id=?",
                (time.time(), next_run, routine_id),
            )
            self._conn.commit()

    def set_routine_enabled(self, routine_id: str, enabled: bool) -> bool:
        with self._lock:
            cursor = self._conn.execute(
                "UPDATE agent_routines SET enabled=? WHERE id=?",
                (1 if enabled else 0, routine_id),
            )
            self._conn.commit()
        return bool(cursor.rowcount)

    def delete_routine(self, routine_id: str) -> bool:
        with self._lock:
            cursor = self._conn.execute("DELETE FROM agent_routines WHERE id=?", (routine_id,))
            self._conn.commit()
        return bool(cursor.rowcount)

    def stats(self) -> dict[str, Any]:
        with self._lock:
            agents = self._conn.execute("SELECT COUNT(*) AS n FROM agents").fetchone()["n"]
            runs = self._conn.execute("SELECT COUNT(*) AS n FROM agent_runs").fetchone()["n"]
            routines = self._conn.execute("SELECT COUNT(*) AS n FROM agent_routines").fetchone()["n"]
        return {"agents": int(agents), "runs": int(runs), "routines": int(routines)}

    def close(self) -> None:
        with self._lock:
            self._conn.close()
