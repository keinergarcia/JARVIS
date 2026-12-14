from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from jarvis.config import ensure_token, load_config, save_config
from jarvis.service.app import create_app


def _config(tmp_path: Path):
    config = load_config(reload=True).model_copy(deep=True)
    config.vision.enabled = False
    config.vision.continuous = False
    config.voice.enabled = False
    config.dashboard.enabled = False
    config.brain.db_path = str(tmp_path / "brain-ui.db")
    config.brain.sources = []
    config.brain.ingest_existing_voice_turns = False
    config.brain.backup_on_start = False
    path = tmp_path / "jarvis.brain.json"
    save_config(config, path)
    return config, path


def test_brain_page_is_served_with_token_and_api_flow(tmp_path: Path, monkeypatch):
    config, config_path = _config(tmp_path)
    monkeypatch.setenv("JARVIS_CONFIG", str(config_path))
    app = create_app(config)
    token = ensure_token()
    headers = {"X-JARVIS-Token": token}
    with TestClient(app) as client:
        page = client.get("/brain")
        assert page.status_code == 200
        assert "BRAIN 3D" in page.text
        assert token[:8] in page.text
        assert "/static/brain.js" in page.text

        status = client.get("/api/brain/status", headers=headers)
        assert status.status_code == 200
        assert status.json()["enabled"] is True

        ingest = client.post(
            "/api/brain/ingest",
            headers=headers,
            json={
                "text": "La interfaz 3D consume nodos reales del cerebro.",
                "title": "Interfaz 3D",
                "source_id": "ui:test",
                "wait": True,
            },
        )
        assert ingest.status_code == 200
        assert ingest.json()["node_id"]

        graph = client.get("/api/brain/graph", headers=headers)
        assert graph.status_code == 200
        assert graph.json()["nodes"]


def test_brain_static_assets_are_real_and_offline():
    root = Path(__file__).resolve().parents[1]
    html = (root / "dashboard" / "brain.html").read_text(encoding="utf-8")
    script = (root / "dashboard" / "brain.js").read_text(encoding="utf-8")
    styles = (root / "dashboard" / "brain.css").read_text(encoding="utf-8")
    assert "brain-canvas" in html
    assert "/static/brain.js" in html
    assert 'const API = "/api/brain"' in script
    assert "/graph?" in script
    assert "requestAnimationFrame" in script
    assert "fetch(" in script and "http://" not in script and "https://" not in script
    assert "brain-panel" in styles
    assert "@media" in styles
