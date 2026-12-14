from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from jarvis.config import ensure_token, load_config, save_config
from jarvis.service.app import create_app


def _test_config(tmp_path: Path):
    config = load_config(reload=True).model_copy(deep=True)
    config.vision.enabled = False
    config.vision.continuous = False
    config.voice.enabled = False
    config.dashboard.enabled = False
    path = tmp_path / "jarvis.autonomy.json"
    save_config(config, path)
    return config, path


def test_autonomy_endpoints(tmp_path: Path, monkeypatch):
    config, config_path = _test_config(tmp_path)
    monkeypatch.setenv("JARVIS_CONFIG", str(config_path))
    app = create_app(config)
    token = ensure_token()
    headers = {"X-JARVIS-Token": token}
    with TestClient(app) as client:
        autonomy = client.get("/api/autonomy", headers=headers)
        assert autonomy.status_code == 200
        assert "missions" in autonomy.json()

        tools = client.get("/api/tools", headers=headers)
        assert tools.status_code == 200
        assert any(tool["name"] == "get_time" for tool in tools.json()["tools"])

        gateway = client.get("/api/models/gateway", headers=headers)
        assert gateway.status_code == 200
        assert "providers" in gateway.json()

        created = client.post(
            "/api/memory/facts",
            headers=headers,
            json={"scope": "test", "key": "color", "value": "azul"},
        )
        assert created.status_code == 200
        fact_id = created.json()["id"]
        search = client.post(
            "/api/memory/search",
            headers=headers,
            json={"query": "color", "scope": "test"},
        )
        assert search.status_code == 200
        assert any(item["id"] == fact_id for item in search.json()["results"])
        assert client.delete(f"/api/memory/facts/{fact_id}", headers=headers).json()["ok"] is True

        mission = client.post(
            "/api/missions",
            headers=headers,
            json={
                "goal": "Misión de prueba",
                "plan": [{"key": "a", "title": "Hora", "tool": "get_time"}],
            },
        )
        assert mission.status_code == 200
        mission_id = mission.json()["mission"]["id"]
        assert mission.json()["mission"]["status"] == "proposed"
        shown = client.get(f"/api/missions/{mission_id}", headers=headers)
        assert shown.status_code == 200
        assert shown.json()["mission"]["id"] == mission_id

        assert client.post(f"/api/missions/{mission_id}/approve", headers=headers).status_code == 200
        assert client.post(
            f"/api/missions/{mission_id}/run",
            headers=headers,
            json={"max_steps": 3},
        ).status_code == 200
        final = None
        for _ in range(60):
            final = client.get(f"/api/missions/{mission_id}", headers=headers).json()
            if final["mission"]["status"] in {"completed", "blocked", "failed"}:
                break
            time.sleep(0.1)
        assert final is not None
        assert final["mission"]["status"] == "completed"

        agents = client.get("/api/agents", headers=headers)
        assert agents.status_code == 200
        assert any(agent["name"] == "Jarvis" for agent in agents.json()["agents"])
        assert client.get("/api/teams", headers=headers).status_code == 200
        assert client.get("/api/cu", headers=headers).status_code == 200
        mouse = client.get("/api/mouse/status", headers=headers)
        assert mouse.status_code == 200
        assert "enabled" in mouse.json()
        embeddings = client.get("/api/memory/embeddings", headers=headers)
        assert embeddings.status_code == 200
        assert embeddings.json()["ok"] is False

        app.state.runtime.mission_store.delete_mission(mission_id)
