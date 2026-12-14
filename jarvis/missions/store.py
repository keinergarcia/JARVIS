"""Durable storage for missions, tasks and mission events.

SQLite in WAL mode, one connection per store, guarded by an RLock. The engine
may run in a worker thread while the API reads from another thread; that is why
the connection is created with ``check_same_thread=False``.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from ..config import DATA_DIR, ensure_dirs
from ..util import new_id, safe_json
from .models import (
    Mission,
    MissionBudget,
    MissionSpent,
    MissionStatus,
    MissionTask,
    TaskStatus,
    new_mission_id,
    new_task_id,
)

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS missions (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    goal TEXT NOT NULL,
    status TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 5,
    budget TEXT NOT NULL DEFAULT '{}',
    spent TEXT NOT NULL DEFAULT '{}',
    checkpoint TEXT NOT NULL DEFAULT '{}',
    acceptance TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    started_at REAL,
    completed_at REAL,
    last_heartbeat REAL,
    error TEXT NOT NULL DEFAULT '',
    metadata TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_missions_status ON missions(status, updated_at DESC);

CREATE TABLE IF NOT EXISTS mission_tasks (
    id TEXT PRIMARY KEY,
    mission_id TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    tool TEXT NOT NULL DEFAULT '',
    args TEXT NOT NULL DEFAULT '{}',
    depends_on TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'pending',
    priority INTEGER NOT NULL DEFAULT 5,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_retries INTEGER NOT NULL DEFAULT 2,
    result TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    verify_tool TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    started_at REAL,
    completed_at REAL,
    FOREIGN KEY(mission_id) REFERENCES missions(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_tasks_mission ON mission_tasks(mission_id, status, created_at);

CREATE TABLE IF NOT EXISTS mission_events (
    id TEXT PRIMARY KEY,
    mission_id TEXT NOT NULL,
    ts REAL NOT NULL,
    type TEXT NOT NULL,
    data TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_mission_events ON mission_events(mission_id, ts DESC);
"""

_MISSION_FIELDS = {
    "title",
    "goal",
    "status",
    "priority",
    "budget",
    "spent",
    "checkpoint",
    "acceptance",
    "updated_at",
    "started_at",
    "completed_at",
    "last_heartbeat",
    "error",
    "metadata",
}

_TASK_FIELDS = {
    "title",
    "description",
    "tool",
    "args",
    "depends_on",
    "status",
    "priority",
    "attempts",
    "max_retries",
    "result",
    "error",
    "verify_tool",
    "updated_at",
    "started_at",
    "completed_at",
}


class MissionStore:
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

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _json(value: Any, default: Any) -> str:
        return json.dumps(safe_json(default if value is None else value), ensure_ascii=False)

    # ------------------------------------------------------------------ missions
    def create_mission(
        self,
        title: str,
        goal: str,
        *,
        budget: MissionBudget | None = None,
        acceptance: str = "",
        priority: int = 5,
        metadata: dict[str, Any] | None = None,
        status: MissionStatus = MissionStatus.PROPOSED,
    ) -> Mission:
        now = time.time()
        if isinstance(budget, dict):
            budget = MissionBudget.from_dict(budget)
        mission = Mission(
            id=new_mission_id(),
            title=(title or goal).strip()[:160],
            goal=goal.strip(),
            status=status,
            priority=max(1, min(int(priority), 10)),
            budget=budget or MissionBudget(),
            acceptance=acceptance,
            created_at=now,
            updated_at=now,
            metadata=metadata or {},
        )
        with self._lock:
            self._conn.execute(
                "INSERT INTO missions(id, title, goal, status, priority, budget, spent, checkpoint, "
                "acceptance, created_at, updated_at, metadata) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    mission.id,
                    mission.title,
                    mission.goal,
                    mission.status.value,
                    mission.priority,
                    self._json(mission.budget.to_dict(), {}),
                    self._json(mission.spent.to_dict(), {}),
                    "{}",
                    mission.acceptance,
                    now,
                    now,
                    self._json(mission.metadata, {}),
                ),
            )
            self._conn.commit()
        return mission

    def get_mission(self, mission_id: str, *, with_tasks: bool = True) -> Mission | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM missions WHERE id = ?", (mission_id,)
            ).fetchone()
            if row is None:
                return None
            tasks: list[MissionTask] = []
            if with_tasks:
                task_rows = self._conn.execute(
                    "SELECT * FROM mission_tasks WHERE mission_id = ? "
                    "ORDER BY priority DESC, created_at ASC",
                    (mission_id,),
                ).fetchall()
                tasks = [MissionTask.from_row(task_row) for task_row in task_rows]
        return Mission.from_row(row, tasks)

    def list_missions(
        self,
        status: MissionStatus | str | None = None,
        *,
        limit: int = 50,
        with_tasks: bool = False,
    ) -> list[Mission]:
        params: list[Any] = []
        where = ""
        if status is not None:
            where = "WHERE status = ?"
            params.append(status.value if isinstance(status, MissionStatus) else str(status))
        params.append(max(1, min(int(limit), 500)))
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM missions {where} ORDER BY updated_at DESC LIMIT ?", params
            ).fetchall()
        missions: list[Mission] = []
        for row in rows:
            tasks: list[MissionTask] = []
            if with_tasks:
                with self._lock:
                    task_rows = self._conn.execute(
                        "SELECT * FROM mission_tasks WHERE mission_id = ? "
                        "ORDER BY priority DESC, created_at ASC",
                        (row["id"],),
                    ).fetchall()
                tasks = [MissionTask.from_row(task_row) for task_row in task_rows]
            missions.append(Mission.from_row(row, tasks))
        return missions

    def update_mission(self, mission_id: str, **fields: Any) -> Mission | None:
        updates: dict[str, Any] = {}
        for key, value in fields.items():
            if key not in _MISSION_FIELDS:
                continue
            if key in {"budget", "spent", "checkpoint", "metadata"}:
                if hasattr(value, "to_dict"):
                    value = value.to_dict()
                updates[key] = self._json(value, {})
            elif key == "status" and isinstance(value, MissionStatus):
                updates[key] = value.value
            else:
                updates[key] = value
        if not updates:
            return self.get_mission(mission_id)
        updates.setdefault("updated_at", time.time())
        columns = ", ".join(f"{key} = ?" for key in updates)
        values = list(updates.values()) + [mission_id]
        with self._lock:
            cursor = self._conn.execute(
                f"UPDATE missions SET {columns} WHERE id = ?", values
            )
            self._conn.commit()
            if cursor.rowcount == 0:
                return None
        return self.get_mission(mission_id)

    def delete_mission(self, mission_id: str) -> bool:
        with self._lock:
            cursor = self._conn.execute("DELETE FROM missions WHERE id = ?", (mission_id,))
            self._conn.execute("DELETE FROM mission_tasks WHERE mission_id = ?", (mission_id,))
            self._conn.execute("DELETE FROM mission_events WHERE mission_id = ?", (mission_id,))
            self._conn.commit()
        return bool(cursor.rowcount)

    # ------------------------------------------------------------------ tasks
    def add_task(
        self,
        mission_id: str,
        title: str,
        *,
        tool: str = "",
        args: dict[str, Any] | None = None,
        depends_on: list[str] | None = None,
        description: str = "",
        priority: int = 5,
        max_retries: int = 2,
        verify_tool: str = "",
    ) -> MissionTask:
        mission = self.get_mission(mission_id, with_tasks=False)
        if mission is None:
            raise KeyError(f"Misión no encontrada: {mission_id}")
        now = time.time()
        task = MissionTask(
            id=new_task_id(),
            mission_id=mission_id,
            title=title.strip()[:200],
            description=description,
            tool=tool,
            args=args or {},
            depends_on=list(depends_on or []),
            priority=max(1, min(int(priority), 10)),
            max_retries=max(0, int(max_retries)),
            verify_tool=verify_tool,
            created_at=now,
            updated_at=now,
        )
        with self._lock:
            self._conn.execute(
                "INSERT INTO mission_tasks(id, mission_id, title, description, tool, args, "
                "depends_on, status, priority, attempts, max_retries, result, error, verify_tool, "
                "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    task.id,
                    task.mission_id,
                    task.title,
                    task.description,
                    task.tool,
                    self._json(task.args, {}),
                    self._json(task.depends_on, []),
                    task.status.value,
                    task.priority,
                    task.attempts,
                    task.max_retries,
                    "",
                    "",
                    task.verify_tool,
                    now,
                    now,
                ),
            )
            self._conn.execute(
                "UPDATE missions SET updated_at = ? WHERE id = ?", (now, mission_id)
            )
            self._conn.commit()
        return task

    def get_task(self, task_id: str) -> MissionTask | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM mission_tasks WHERE id = ?", (task_id,)
            ).fetchone()
        return MissionTask.from_row(row) if row else None

    def update_task(self, task_id: str, **fields: Any) -> MissionTask | None:
        updates: dict[str, Any] = {}
        for key, value in fields.items():
            if key not in _TASK_FIELDS:
                continue
            if key in {"args", "depends_on"}:
                updates[key] = self._json(value, {} if key == "args" else [])
            elif key == "status" and isinstance(value, TaskStatus):
                updates[key] = value.value
            else:
                updates[key] = value
        if not updates:
            return self.get_task(task_id)
        updates.setdefault("updated_at", time.time())
        columns = ", ".join(f"{key} = ?" for key in updates)
        values = list(updates.values()) + [task_id]
        with self._lock:
            cursor = self._conn.execute(
                f"UPDATE mission_tasks SET {columns} WHERE id = ?", values
            )
            self._conn.commit()
            if cursor.rowcount == 0:
                return None
        return self.get_task(task_id)

    def next_ready_task(self, mission_id: str) -> MissionTask | None:
        mission = self.get_mission(mission_id)
        if mission is None:
            return None
        by_id = {task.id: task for task in mission.tasks}
        candidates: list[MissionTask] = []
        for task in mission.tasks:
            if task.status not in {TaskStatus.PENDING, TaskStatus.READY}:
                continue
            if all(
                by_id.get(dep) is not None and by_id[dep].status == TaskStatus.COMPLETED
                for dep in task.depends_on
            ):
                candidates.append(task)
        if not candidates:
            return None
        candidates.sort(key=lambda task: (-task.priority, task.created_at, task.id))
        return candidates[0]

    def claim_task(self, task_id: str) -> MissionTask | None:
        now = time.time()
        with self._lock:
            cursor = self._conn.execute(
                "UPDATE mission_tasks SET status='running', started_at=?, updated_at=?, "
                "attempts=attempts+1 WHERE id=? AND status IN ('pending','ready')",
                (now, now, task_id),
            )
            self._conn.commit()
            if cursor.rowcount == 0:
                return None
        return self.get_task(task_id)

    def recover(self) -> dict[str, int]:
        """Return interrupted work to a runnable state after a restart."""
        now = time.time()
        with self._lock:
            missions = self._conn.execute(
                "UPDATE missions SET status='queued', updated_at=?, "
                "error='recuperada tras reinicio' WHERE status='running'",
                (now,),
            ).rowcount
            tasks = self._conn.execute(
                "UPDATE mission_tasks SET status='ready', updated_at=? WHERE status='running'",
                (now,),
            ).rowcount
            self._conn.commit()
        return {"missions": int(missions or 0), "tasks": int(tasks or 0)}

    # ------------------------------------------------------------------ events
    def add_event(self, mission_id: str, type_: str, data: dict[str, Any] | None = None) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO mission_events(id, mission_id, ts, type, data) VALUES (?,?,?,?,?)",
                (new_id("mev"), mission_id, time.time(), type_, self._json(data or {}, {})),
            )
            self._conn.commit()

    def events(self, mission_id: str, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM mission_events WHERE mission_id = ? ORDER BY ts DESC LIMIT ?",
                (mission_id, max(1, min(limit, 500))),
            ).fetchall()
        result = []
        for row in rows:
            try:
                data = json.loads(row["data"] or "{}")
            except json.JSONDecodeError:
                data = {}
            result.append(
                {"id": row["id"], "ts": row["ts"], "type": row["type"], "data": data}
            )
        return result

    # ------------------------------------------------------------------ stats
    def stats(self) -> dict[str, Any]:
        with self._lock:
            mission_rows = self._conn.execute(
                "SELECT status, COUNT(*) AS n FROM missions GROUP BY status"
            ).fetchall()
            task_rows = self._conn.execute(
                "SELECT status, COUNT(*) AS n FROM mission_tasks GROUP BY status"
            ).fetchall()
        return {
            "missions": {row["status"]: int(row["n"]) for row in mission_rows},
            "tasks": {row["status"]: int(row["n"]) for row in task_rows},
        }

    def close(self) -> None:
        with self._lock:
            self._conn.close()
