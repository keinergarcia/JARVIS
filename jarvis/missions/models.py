"""Mission and task models.

A mission is a goal with a persisted DAG of tasks, a budget and a checkpoint.
Nothing here executes anything: the engine owns execution, the store owns
durability and the planner owns decomposition.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from ..util import new_id


class MissionStatus(str, Enum):
    PROPOSED = "proposed"
    APPROVED = "approved"
    QUEUED = "queued"
    RUNNING = "running"
    PAUSED = "paused"
    BLOCKED = "blocked"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def terminal(self) -> bool:
        return self in {
            MissionStatus.COMPLETED,
            MissionStatus.FAILED,
            MissionStatus.CANCELLED,
        }

    @property
    def active(self) -> bool:
        return self in {
            MissionStatus.APPROVED,
            MissionStatus.QUEUED,
            MissionStatus.RUNNING,
        }


class TaskStatus(str, Enum):
    PENDING = "pending"
    READY = "ready"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    BLOCKED = "blocked"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"

    @property
    def terminal(self) -> bool:
        return self in {
            TaskStatus.COMPLETED,
            TaskStatus.FAILED,
            TaskStatus.BLOCKED,
            TaskStatus.SKIPPED,
            TaskStatus.CANCELLED,
        }


@dataclass(slots=True)
class MissionBudget:
    max_steps: int = 20
    max_seconds: float = 900.0
    max_retries: int = 2
    max_tasks: int = 50

    def to_dict(self) -> dict[str, Any]:
        return {
            "max_steps": self.max_steps,
            "max_seconds": self.max_seconds,
            "max_retries": self.max_retries,
            "max_tasks": self.max_tasks,
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any] | None) -> "MissionBudget":
        value = value or {}
        return cls(
            max_steps=max(1, int(value.get("max_steps", 20))),
            max_seconds=max(5.0, float(value.get("max_seconds", 900.0))),
            max_retries=max(0, int(value.get("max_retries", 2))),
            max_tasks=max(1, int(value.get("max_tasks", 50))),
        )


@dataclass(slots=True)
class MissionSpent:
    steps: int = 0
    seconds: float = 0.0
    retries: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "steps": self.steps,
            "seconds": round(self.seconds, 3),
            "retries": self.retries,
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any] | None) -> "MissionSpent":
        value = value or {}
        return cls(
            steps=int(value.get("steps", 0)),
            seconds=float(value.get("seconds", 0.0)),
            retries=int(value.get("retries", 0)),
        )


@dataclass(slots=True)
class MissionTask:
    id: str
    mission_id: str
    title: str
    description: str = ""
    tool: str = ""
    args: dict[str, Any] = field(default_factory=dict)
    depends_on: list[str] = field(default_factory=list)
    status: TaskStatus = TaskStatus.PENDING
    priority: int = 5
    attempts: int = 0
    max_retries: int = 2
    result: str = ""
    error: str = ""
    verify_tool: str = ""
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    started_at: float | None = None
    completed_at: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "mission_id": self.mission_id,
            "title": self.title,
            "description": self.description,
            "tool": self.tool,
            "args": self.args,
            "depends_on": list(self.depends_on),
            "status": self.status.value,
            "priority": self.priority,
            "attempts": self.attempts,
            "max_retries": self.max_retries,
            "result": self.result,
            "error": self.error,
            "verify_tool": self.verify_tool,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
        }

    @classmethod
    def from_row(cls, row: Any) -> "MissionTask":
        import json

        def _json(value: Any, default: Any) -> Any:
            try:
                return json.loads(value or "")
            except (TypeError, ValueError):
                return default

        return cls(
            id=row["id"],
            mission_id=row["mission_id"],
            title=row["title"],
            description=row["description"] or "",
            tool=row["tool"] or "",
            args=_json(row["args"], {}),
            depends_on=_json(row["depends_on"], []),
            status=TaskStatus(row["status"]),
            priority=int(row["priority"] or 5),
            attempts=int(row["attempts"] or 0),
            max_retries=int(row["max_retries"] or 2),
            result=row["result"] or "",
            error=row["error"] or "",
            verify_tool=row["verify_tool"] or "",
            created_at=float(row["created_at"]),
            updated_at=float(row["updated_at"]),
            started_at=row["started_at"],
            completed_at=row["completed_at"],
        )


@dataclass(slots=True)
class Mission:
    id: str
    title: str
    goal: str
    status: MissionStatus = MissionStatus.PROPOSED
    priority: int = 5
    budget: MissionBudget = field(default_factory=MissionBudget)
    spent: MissionSpent = field(default_factory=MissionSpent)
    checkpoint: dict[str, Any] = field(default_factory=dict)
    acceptance: str = ""
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    started_at: float | None = None
    completed_at: float | None = None
    last_heartbeat: float | None = None
    error: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    tasks: list[MissionTask] = field(default_factory=list)

    @property
    def completed_tasks(self) -> int:
        return sum(1 for task in self.tasks if task.status == TaskStatus.COMPLETED)

    @property
    def progress(self) -> float:
        if not self.tasks:
            return 0.0
        return round(100.0 * self.completed_tasks / len(self.tasks), 1)

    def to_dict(self, *, include_tasks: bool = True) -> dict[str, Any]:
        value: dict[str, Any] = {
            "id": self.id,
            "title": self.title,
            "goal": self.goal,
            "status": self.status.value,
            "priority": self.priority,
            "budget": self.budget.to_dict(),
            "spent": self.spent.to_dict(),
            "checkpoint": self.checkpoint,
            "acceptance": self.acceptance,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "last_heartbeat": self.last_heartbeat,
            "error": self.error,
            "metadata": self.metadata,
            "progress": self.progress,
            "completed_tasks": self.completed_tasks,
            "task_count": len(self.tasks),
        }
        if include_tasks:
            value["tasks"] = [task.to_dict() for task in self.tasks]
        return value

    @classmethod
    def from_row(cls, row: Any, tasks: list[MissionTask] | None = None) -> "Mission":
        import json

        def _json(value: Any, default: Any) -> Any:
            try:
                return json.loads(value or "")
            except (TypeError, ValueError):
                return default

        return cls(
            id=row["id"],
            title=row["title"],
            goal=row["goal"],
            status=MissionStatus(row["status"]),
            priority=int(row["priority"] or 5),
            budget=MissionBudget.from_dict(_json(row["budget"], {})),
            spent=MissionSpent.from_dict(_json(row["spent"], {})),
            checkpoint=_json(row["checkpoint"], {}),
            acceptance=row["acceptance"] or "",
            created_at=float(row["created_at"]),
            updated_at=float(row["updated_at"]),
            started_at=row["started_at"],
            completed_at=row["completed_at"],
            last_heartbeat=row["last_heartbeat"],
            error=row["error"] or "",
            metadata=_json(row["metadata"], {}),
            tasks=tasks or [],
        )


def new_mission_id() -> str:
    return new_id("mis")


def new_task_id() -> str:
    return new_id("tsk")
