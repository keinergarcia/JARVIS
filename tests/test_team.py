from __future__ import annotations

from pathlib import Path

from jarvis.agents import AgentStore, TeamRunner


class FakeRuntime:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def run(self, agent_id: str, prompt: str):
        self.calls.append((agent_id, prompt))
        return {"status": "completed", "result": f"aportacion de {agent_id}"}


def test_team_runs_members_then_lead(tmp_path: Path):
    store = AgentStore(tmp_path / "agents.db")
    lead = store.upsert_agent(name="Jarvis", role="Coordinador", tools=[], budget={"max_steps": 2})
    researcher = store.upsert_agent(name="Researcher", role="Investigador", tools=[])
    critic = store.upsert_agent(name="Critic", role="Revisor", tools=[])
    runtime = FakeRuntime()
    team = TeamRunner(store, runtime, path=tmp_path / "teams.db")

    result = team.run("Investiga algo")

    assert result["status"] == "completed"
    assert [item["agent"] for item in result["contributions"]] == ["Researcher", "Critic"]
    # Two contributions plus the lead's synthesis.
    assert len(runtime.calls) == 3
    assert runtime.calls[-1][0] == lead.id
    assert "aportacion" in result["summary"]
    assert team.get(result["team_id"])["goal"] == "Investiga algo"


def test_team_accepts_explicit_members(tmp_path: Path):
    store = AgentStore(tmp_path / "agents.db")
    store.upsert_agent(name="Jarvis", role="Coordinador", tools=[])
    researcher = store.upsert_agent(name="Researcher", role="Investigador", tools=[])
    store.upsert_agent(name="Critic", role="Revisor", tools=[])
    runtime = FakeRuntime()
    team = TeamRunner(store, runtime, path=tmp_path / "teams.db")

    result = team.run("Investiga", members=["Researcher"])
    assert [item["agent"] for item in result["contributions"]] == ["Researcher"]
