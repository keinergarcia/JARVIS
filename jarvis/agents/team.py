"""Bounded agent team collaboration.

The team runner is deliberately sequential and bounded: each specialist gets
the goal plus the relevant output of the agents before it, and the lead writes
the final synthesis. No agent can spawn another team, so a goal cannot fork
into an unbounded tree.

This is collaboration without a free-form group chat: every contribution is a
persisted run with its own tools, budget and memory scope.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterable

from ..config import DATA_DIR, ensure_dirs
from ..util import new_id, truncate
from .models import AgentProfile
from .runtime import AgentRuntime
from .store import AgentStore

SCHEMA = """
CREATE TABLE IF NOT EXISTS team_runs (
    id TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    goal TEXT NOT NULL,
    members TEXT NOT NULL DEFAULT '[]',
    contributions TEXT NOT NULL DEFAULT '[]',
    summary TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'running',
    error TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_team_runs_ts ON team_runs(ts DESC);
"""


class TeamRunner:
    def __init__(
        self,
        store: AgentStore,
        runtime: AgentRuntime,
        *,
        path: Path | str | None = None,
        max_members: int = 4,
        bus: Any | None = None,
    ) -> None:
        ensure_dirs()
        self.store = store
        self.runtime = runtime
        self.max_members = max(1, min(int(max_members), 6))
        self.bus = bus
        self.path = Path(path) if path else DATA_DIR / "jarvis.db"
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=20)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    # ------------------------------------------------------------------ selection
    def _lead(self, agents: list[AgentProfile]) -> AgentProfile | None:
        for agent in agents:
            if agent.name.casefold() in {"jarvis", "coordinator", "lead"}:
                return agent
        return agents[0] if agents else None

    def _members(
        self,
        agents: list[AgentProfile],
        requested: Iterable[str] | None,
    ) -> list[AgentProfile]:
        by_name = {agent.name.casefold(): agent for agent in agents}
        by_id = {agent.id: agent for agent in agents}
        selected: list[AgentProfile] = []
        if requested:
            for value in requested:
                agent = by_name.get(str(value).casefold()) or by_id.get(str(value))
                if agent is not None and agent not in selected:
                    selected.append(agent)
        else:
            # Default team: the researcher and the critic. It is the cheapest
            # useful pair for a general question and avoids running every agent.
            for name in ("researcher", "critic"):
                agent = by_name.get(name)
                if agent is not None:
                    selected.append(agent)
            if not selected:
                selected = [agent for agent in agents if agent.name.casefold() != "jarvis"][:2]
        return selected[: self.max_members]

    # ------------------------------------------------------------------ execution
    def run(
        self,
        goal: str,
        *,
        members: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        goal = (goal or "").strip()
        if not goal:
            raise ValueError("El objetivo del equipo está vacío")
        agents = self.store.list_agents(enabled=True)
        if not agents:
            raise RuntimeError("No hay agentes configurados")
        lead = self._lead(agents)
        selected = self._members(agents, members)
        if lead is not None:
            selected = [agent for agent in selected if agent.id != lead.id]
        if not selected:
            raise RuntimeError("El equipo no tiene miembros además del coordinador")

        team_id = new_id("team")
        started = time.time()
        contributions: list[dict[str, Any]] = []
        status = "completed"
        error = ""
        with self._lock:
            self._conn.execute(
                "INSERT INTO team_runs(id, ts, goal, members, status) VALUES (?,?,?,?,?)",
                (
                    team_id,
                    started,
                    goal,
                    json.dumps([agent.to_dict() for agent in selected], ensure_ascii=False),
                    "running",
                ),
            )
            self._conn.commit()

        try:
            prior = ""
            for index, agent in enumerate(selected, start=1):
                prompt = (
                    f"Objetivo del equipo: {goal}\n\n"
                    f"Eres {agent.name} ({agent.role}). Aporta tu parte concreta, "
                    f"sin repetir el trabajo de los demás. Si no puedes aportar nada "
                    f"útil, dilo.\n\n"
                    f"Aportaciones anteriores:\n{prior or '(ninguna)'}"
                )
                try:
                    result = self.runtime.run(agent.id, prompt)
                    text = str(result.get("result") or "")
                    item_status = str(result.get("status") or "completed")
                except Exception as exc:
                    text = ""
                    item_status = "failed"
                    error = f"{agent.name}: {type(exc).__name__}: {exc}"
                contributions.append(
                    {
                        "step": index,
                        "agent_id": agent.id,
                        "agent": agent.name,
                        "status": item_status,
                        "result": truncate(text, 8000),
                    }
                )
                prior += f"\n[{agent.name}]\n{truncate(text, 3000)}\n"

            summary = ""
            if lead is not None:
                synthesis_prompt = (
                    f"Objetivo: {goal}\n\n"
                    "Eres el coordinador. Sintetiza las aportaciones en una respuesta "
                    "final clara y verificable. Señala desacuerdos y lo que falte. No "
                    "inventes resultados.\n\n"
                    f"Aportaciones:\n{prior}"
                )
                try:
                    synthesis = self.runtime.run(lead.id, synthesis_prompt)
                    summary = str(synthesis.get("result") or "")
                except Exception as exc:
                    error = f"{lead.name}: {type(exc).__name__}: {exc}"
                    status = "partial"
            if not summary:
                summary = prior.strip()
        except Exception as exc:
            status = "failed"
            error = f"{type(exc).__name__}: {exc}"

        with self._lock:
            self._conn.execute(
                "UPDATE team_runs SET contributions=?, summary=?, status=?, error=? WHERE id=?",
                (
                    json.dumps(contributions, ensure_ascii=False),
                    truncate(summary, 30000),
                    status,
                    truncate(error, 4000),
                    team_id,
                ),
            )
            self._conn.commit()
        self._publish(
            "team.completed" if status == "completed" else "team.failed",
            f"Equipo: {status}",
            {"team_id": team_id, "goal": goal, "members": len(selected)},
        )
        return {
            "team_id": team_id,
            "goal": goal,
            "status": status,
            "members": [agent.to_dict() for agent in selected],
            "contributions": contributions,
            "summary": summary,
            "error": error,
            "elapsed_s": round(time.time() - started, 2),
        }

    # ------------------------------------------------------------------ reads
    def get(self, team_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM team_runs WHERE id=?", (team_id,)).fetchone()
        if row is None:
            return None
        try:
            members = json.loads(row["members"] or "[]")
        except json.JSONDecodeError:
            members = []
        try:
            contributions = json.loads(row["contributions"] or "[]")
        except json.JSONDecodeError:
            contributions = []
        return {
            "team_id": row["id"],
            "ts": row["ts"],
            "goal": row["goal"],
            "members": members,
            "contributions": contributions,
            "summary": row["summary"],
            "status": row["status"],
            "error": row["error"],
        }

    def list(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, ts, goal, status FROM team_runs ORDER BY ts DESC LIMIT ?",
                (max(1, min(int(limit), 100)),),
            ).fetchall()
        return [dict(row) for row in rows]

    def _publish(self, type_: str, summary: str, data: dict[str, Any]) -> None:
        if self.bus is None:
            return
        try:
            from ..events import Event

            self.bus.publish(Event(type=type_, summary=summary, data=data))
        except Exception:
            pass

    def close(self) -> None:
        with self._lock:
            self._conn.close()
