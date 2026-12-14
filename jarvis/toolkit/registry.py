"""Typed tool registry with risk gates, approvals and an audit trail.

Tools are plain callables with a JSON-schema declaration. The registry is the
only place that decides whether a call is allowed to run; agents never receive
a raw callable they can invoke around the gate.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import inspect
import json
import re
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

from ..config import DATA_DIR, ensure_dirs
from ..events import Event
from ..safety.approvals import ApprovalBroker
from ..safety.paths import PathGuard
from ..safety.risk import Decision, RiskTier, SafetyPolicy
from ..util import new_id, safe_json, truncate

_NAME_RE = re.compile(r"^[a-z][a-z0-9_.-]{1,63}$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS tool_runs (
    id TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    tool TEXT NOT NULL,
    args TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '',
    agent_id TEXT NOT NULL DEFAULT '',
    mission_id TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_tool_runs_ts ON tool_runs(ts DESC);
CREATE INDEX IF NOT EXISTS idx_tool_runs_tool ON tool_runs(tool, ts DESC);
"""


@dataclass(slots=True)
class ToolContext:
    """Everything a tool may touch, injected at execution time."""

    workspace: Path
    paths: PathGuard
    memory: Any = None
    missions: Any = None
    agents: Any = None
    config: Any = None
    publish: Callable[[str, str, dict[str, Any]], None] | None = None
    screen: Callable[[str], Any] | None = None
    windows: Callable[[], Any] | None = None
    active_window: Callable[[], Any] | None = None
    automation: Any = None
    research: Callable[[str], Any] | None = None
    cu: Any = None
    mouse: Any = None
    agent_id: str = ""
    mission_id: str = ""


@dataclass(slots=True)
class ToolResult:
    ok: bool
    data: Any = None
    error: str = ""
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "data": safe_json(self.data),
            "error": self.error,
            "meta": safe_json(self.meta),
        }

    def __str__(self) -> str:
        if self.ok:
            return str(self.data)
        return f"ERROR: {self.error}"


@dataclass(slots=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[..., Any]
    risk: RiskTier = RiskTier.ASK
    category: str = "general"
    timeout_s: float = 30.0
    required: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
            "risk": self.risk.value,
            "category": self.category,
            "timeout_s": self.timeout_s,
            "required": list(self.required),
            "tags": list(self.tags),
        }

    def schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class ToolRegistry:
    def __init__(
        self,
        *,
        safety: SafetyPolicy | None = None,
        approvals: ApprovalBroker | None = None,
        path: Path | str | None = None,
        bus: Any | None = None,
    ) -> None:
        ensure_dirs()
        self.safety = safety or SafetyPolicy()
        self.approvals = approvals
        self.bus = bus
        self.path = Path(path) if path else DATA_DIR / "jarvis.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=20)
        self._conn.row_factory = sqlite3.Row
        self._tools: dict[str, ToolSpec] = {}
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    # ------------------------------------------------------------------ registry
    def register(self, spec: ToolSpec) -> None:
        if not _NAME_RE.match(spec.name):
            raise ValueError(f"Nombre de herramienta inválido: {spec.name}")
        if spec.name in self._tools:
            raise ValueError(f"Herramienta duplicada: {spec.name}")
        self._tools[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return sorted(self._tools)

    def list(self) -> list[dict[str, Any]]:
        return [self._tools[name].to_dict() for name in self.names()]

    def schemas(self, names: Iterable[str] | None = None) -> list[dict[str, Any]]:
        selected = set(names) if names is not None else None
        return [
            spec.schema()
            for name, spec in sorted(self._tools.items())
            if selected is None or name in selected
        ]

    def describe(self) -> str:
        lines = []
        for name in self.names():
            spec = self._tools[name]
            lines.append(f"- {name} [{spec.risk.value}] ({spec.category}): {spec.description}")
        return "\n".join(lines)

    # ------------------------------------------------------------------ execution
    def execute(
        self,
        name: str,
        args: dict[str, Any] | None = None,
        *,
        context: ToolContext | None = None,
        approved: bool = False,
        allowed_tools: Iterable[str] | None = None,
        agent_id: str = "",
        mission_id: str = "",
        timeout: float | None = None,
    ) -> ToolResult:
        spec = self._tools.get(name)
        if spec is None:
            return ToolResult(False, error=f"Herramienta desconocida: {name}")
        if allowed_tools is not None and name not in set(allowed_tools):
            return self._denied(name, args or {}, "La herramienta no está concedida a este agente", agent_id, mission_id)

        payload = dict(args or {})
        error = self._validate(spec, payload)
        if error:
            return self._denied(name, payload, error, agent_id, mission_id)

        decision = self.safety.evaluate(name, payload, declared=spec.risk)
        if not decision.allowed:
            return self._denied(name, payload, decision.reason, agent_id, mission_id, decision)

        if decision.needs_approval and not approved:
            if self.approvals is None:
                return self._denied(
                    name,
                    payload,
                    "Requiere aprobación y no hay broker de aprobaciones",
                    agent_id,
                    mission_id,
                    decision,
                )
            ticket = self.approvals.request(
                name,
                payload,
                risk=decision.tier.value,
                reason=decision.reason,
                requested_by=agent_id or "tool",
                timeout=timeout,
            )
            ok, reason = self.approvals.wait(ticket.id, timeout)
            if not ok:
                return self._denied(
                    name,
                    payload,
                    f"Aprobación denegada ({reason})",
                    agent_id,
                    mission_id,
                    decision,
                )

        started = time.perf_counter()
        try:
            value = self._invoke(spec, payload, context, timeout)
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            if isinstance(value, ToolResult):
                result = value
            else:
                result = ToolResult(True, data=value)
            result.meta.setdefault("tool", name)
            result.meta.setdefault("risk", decision.tier.value)
            result.meta.setdefault("duration_ms", elapsed_ms)
            self._audit(name, payload, "ok" if result.ok else "error", elapsed_ms, result.error, agent_id, mission_id)
            self._publish("tool.executed", name, result, agent_id, mission_id)
            return result
        except Exception as exc:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            error_text = f"{type(exc).__name__}: {exc}"
            self._audit(name, payload, "error", elapsed_ms, error_text, agent_id, mission_id)
            self._publish("tool.failed", name, ToolResult(False, error=error_text), agent_id, mission_id)
            return ToolResult(False, error=error_text, meta={"tool": name, "duration_ms": elapsed_ms})

    def _invoke(
        self,
        spec: ToolSpec,
        args: dict[str, Any],
        context: ToolContext | None,
        timeout: float | None,
    ) -> Any:
        handler = spec.handler
        kwargs = dict(args)
        signature = inspect.signature(handler)
        if "context" in signature.parameters:
            kwargs["context"] = context
        if not any(param.kind == inspect.Parameter.VAR_KEYWORD for param in signature.parameters.values()):
            kwargs = {key: value for key, value in kwargs.items() if key in signature.parameters}

        limit = spec.timeout_s if timeout is None else timeout
        if inspect.iscoroutinefunction(handler):
            coro = handler(**kwargs)
            return self._run_coro(coro, limit)

        pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        future = pool.submit(handler, **kwargs)
        try:
            return future.result(timeout=limit)
        finally:
            # Do not wait for a timed-out handler; the caller gets its error
            # now and the worker is left to finish in the background.
            pool.shutdown(wait=False, cancel_futures=True)

    @staticmethod
    def _run_coro(coro: Any, timeout: float) -> Any:
        def runner() -> Any:
            return asyncio.run(coro)

        pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        future = pool.submit(runner)
        try:
            return future.result(timeout=timeout)
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    def _validate(self, spec: ToolSpec, args: dict[str, Any]) -> str:
        for key in spec.required:
            if key not in args or args[key] in (None, ""):
                return f"Falta el parámetro obligatorio: {key}"
        properties = (spec.parameters or {}).get("properties") or {}
        for key, value in args.items():
            rule = properties.get(key)
            if not isinstance(rule, dict):
                continue
            expected = rule.get("type")
            if expected == "string" and not isinstance(value, str):
                return f"El parámetro {key} debe ser texto"
            if expected == "integer" and (not isinstance(value, int) or isinstance(value, bool)):
                return f"El parámetro {key} debe ser entero"
            if expected == "number" and not isinstance(value, (int, float)):
                return f"El parámetro {key} debe ser numérico"
            if expected == "boolean" and not isinstance(value, bool):
                return f"El parámetro {key} debe ser booleano"
            if expected == "array" and not isinstance(value, list):
                return f"El parámetro {key} debe ser una lista"
            if expected == "object" and not isinstance(value, dict):
                return f"El parámetro {key} debe ser un objeto"
        return ""

    # ------------------------------------------------------------------ audit
    def _audit(
        self,
        tool: str,
        args: dict[str, Any],
        status: str,
        duration_ms: int,
        error: str,
        agent_id: str,
        mission_id: str,
    ) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO tool_runs(id, ts, tool, args, status, duration_ms, error, agent_id, mission_id) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    new_id("run"),
                    time.time(),
                    tool,
                    json.dumps(safe_json(args), ensure_ascii=False),
                    status,
                    duration_ms,
                    truncate(error, 2000),
                    agent_id,
                    mission_id,
                ),
            )
            self._conn.commit()

    def _denied(
        self,
        tool: str,
        args: dict[str, Any],
        reason: str,
        agent_id: str,
        mission_id: str,
        decision: Decision | None = None,
    ) -> ToolResult:
        self._audit(tool, args, "denied", 0, reason, agent_id, mission_id)
        self._publish(
            "tool.denied",
            tool,
            ToolResult(False, error=reason, meta=decision.to_dict() if decision else {}),
            agent_id,
            mission_id,
        )
        return ToolResult(False, error=reason, meta=decision.to_dict() if decision else {})

    def _publish(
        self,
        type_: str,
        tool: str,
        result: ToolResult,
        agent_id: str,
        mission_id: str,
    ) -> None:
        if self.bus is None:
            return
        try:
            self.bus.publish(
                Event(
                    type=type_,
                    summary=f"{tool}: {'ok' if result.ok else 'error'}",
                    severity="info" if result.ok else "warning",
                    data={
                        "tool": tool,
                        "agent_id": agent_id,
                        "mission_id": mission_id,
                        "ok": result.ok,
                        "error": truncate(result.error, 300),
                    },
                )
            )
        except Exception:
            pass

    # ------------------------------------------------------------------ stats
    def recent_runs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM tool_runs ORDER BY ts DESC LIMIT ?",
                (max(1, min(limit, 500)),),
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
                    "tool": row["tool"],
                    "args": args,
                    "status": row["status"],
                    "duration_ms": row["duration_ms"],
                    "error": row["error"],
                    "agent_id": row["agent_id"],
                    "mission_id": row["mission_id"],
                }
            )
        return result

    def stats(self) -> dict[str, Any]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT status, COUNT(*) AS n FROM tool_runs GROUP BY status"
            ).fetchall()
        return {"tools": len(self._tools), "runs": {row["status"]: int(row["n"]) for row in rows}}

    def close(self) -> None:
        with self._lock:
            self._conn.close()
