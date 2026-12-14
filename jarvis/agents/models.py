"""Agent profiles, runs and messages."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any

from ..util import new_id


@dataclass(slots=True)
class AgentProfile:
    id: str
    name: str
    role: str
    instructions: str
    tools: list[str] = field(default_factory=list)
    model: str = ""
    budget: dict[str, Any] = field(default_factory=dict)
    permissions: dict[str, Any] = field(default_factory=dict)
    memory_scope: str = ""
    schedule: dict[str, Any] = field(default_factory=dict)
    enabled: bool = True
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    def scope(self) -> str:
        return self.memory_scope or f"agent:{self.id}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "role": self.role,
            "instructions": self.instructions,
            "tools": list(self.tools),
            "model": self.model,
            "budget": self.budget,
            "permissions": self.permissions,
            "memory_scope": self.scope(),
            "schedule": self.schedule,
            "enabled": self.enabled,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_row(cls, row: Any) -> "AgentProfile":
        def _json(value: Any, default: Any) -> Any:
            try:
                return json.loads(value or "")
            except (TypeError, ValueError):
                return default

        return cls(
            id=row["id"],
            name=row["name"],
            role=row["role"],
            instructions=row["instructions"] or "",
            tools=_json(row["tools"], []),
            model=row["model"] or "",
            budget=_json(row["budget"], {}),
            permissions=_json(row["permissions"], {}),
            memory_scope=row["memory_scope"] or "",
            schedule=_json(row["schedule"], {}),
            enabled=bool(row["enabled"]),
            created_at=float(row["created_at"]),
            updated_at=float(row["updated_at"]),
        )


@dataclass(slots=True)
class AgentRun:
    id: str
    agent_id: str
    prompt: str
    status: str = "running"
    result: str = ""
    error: str = ""
    steps: int = 0
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    budget: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "agent_id": self.agent_id,
            "prompt": self.prompt,
            "status": self.status,
            "result": self.result,
            "error": self.error,
            "steps": self.steps,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "budget": self.budget,
        }


@dataclass(slots=True)
class AgentRoutine:
    id: str
    agent_id: str
    name: str
    prompt: str
    every_seconds: int | None = None
    at_time: str = ""
    enabled: bool = True
    last_run: float | None = None
    next_run: float | None = None
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "agent_id": self.agent_id,
            "name": self.name,
            "prompt": self.prompt,
            "every_seconds": self.every_seconds,
            "at_time": self.at_time,
            "enabled": self.enabled,
            "last_run": self.last_run,
            "next_run": self.next_run,
            "created_at": self.created_at,
        }


def new_agent_id() -> str:
    return new_id("agt")


def new_run_id() -> str:
    return new_id("arn")


def new_routine_id() -> str:
    return new_id("rtn")
