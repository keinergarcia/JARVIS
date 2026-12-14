from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from brain.api import router
from brain.service import BrainService
from jarvis.config import load_config


def _client(tmp_path: Path) -> tuple[TestClient, BrainService]:
    config = load_config(reload=True).model_copy(deep=True)
    config.brain.db_path = str(tmp_path / "brain-api.db")
    config.brain.sources = []
    config.brain.ingest_existing_voice_turns = False
    service = BrainService(config)
    app = FastAPI()
    app.state.runtime = SimpleNamespace(brain=service)
    app.include_router(router)
    return TestClient(app), service


def test_brain_api_full_flow(tmp_path: Path):
    client, service = _client(tmp_path)
    try:
        status = client.get("/api/brain/status")
        assert status.status_code == 200
        assert status.json()["enabled"] is True

        ingested = client.post(
            "/api/brain/ingest",
            json={
                "text": "JARVIS BRAIN guarda recuerdos locales con SQLite y FTS5.",
                "title": "Memoria local",
                "kind": "semantic",
                "source_id": "api:test",
                "wait": True,
            },
        )
        assert ingested.status_code == 200
        node_id = ingested.json()["node_id"]
        assert node_id

        search = client.post(
            "/api/brain/search",
            json={"query": "SQLite FTS5", "limit": 5},
        )
        assert search.status_code == 200
        assert search.json()["hits"]

        graph = client.get("/api/brain/graph", params={"limit": 30})
        assert graph.status_code == 200
        assert graph.json()["nodes"]

        node = client.get(f"/api/brain/node/{node_id}")
        assert node.status_code == 200
        assert node.json()["node"]["id"] == node_id

        timeline = client.get("/api/brain/timeline", params={"limit": 20})
        assert timeline.status_code == 200
        assert timeline.json()["items"]

        projects = client.get("/api/brain/projects")
        assert projects.status_code == 200
        assert isinstance(projects.json()["projects"], list)

        feedback = client.post(
            "/api/brain/feedback",
            json={"node_id": node_id, "rating": 1, "comment": "útil"},
        )
        assert feedback.status_code == 200
        assert feedback.json()["feedback"]["rating"] == 1

        export = client.get("/api/brain/export", params={"limit": 100})
        assert export.status_code == 200
        assert export.json()["nodes"]

        metrics = client.get("/api/brain/metrics")
        assert metrics.status_code == 200
        assert metrics.json()["metrics"]["active_nodes"] >= 1
    finally:
        service.stop()


def test_brain_api_validation_and_missing_service(tmp_path: Path):
    client, service = _client(tmp_path)
    try:
        bad = client.post("/api/brain/ingest", json={})
        assert bad.status_code == 400
        invalid = client.post("/api/brain/search", json={"query": ""})
        assert invalid.status_code == 422
        missing = client.get("/api/brain/node/bnd_missing")
        assert missing.status_code == 404
    finally:
        service.stop()

    app = FastAPI()
    app.state.runtime = SimpleNamespace(brain=None)
    app.include_router(router)
    unavailable = TestClient(app).get("/api/brain/status")
    assert unavailable.status_code == 503
