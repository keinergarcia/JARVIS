from __future__ import annotations

import io
import json

from jarvis.config import load_config
from jarvis.intelligence.brain import VoiceBrain


class _FakeStdout:
    def __iter__(self):
        yield (
            json.dumps(
                {
                    "type": "text",
                    "sessionID": "ses_metric",
                    "part": {"text": "Hola desde el CLI."},
                },
                ensure_ascii=False,
            )
            + "\n"
        )


class _FakeProcess:
    def __init__(self) -> None:
        self.stdout = _FakeStdout()
        self.stderr = io.StringIO("")
        self.returncode = 0

    def poll(self):
        return 0

    def wait(self, timeout=None):
        return 0

    def terminate(self):
        return None

    def kill(self):
        return None


def test_opencode_cli_measures_first_token_without_waiting_for_communicate(monkeypatch):
    config = load_config(reload=True).model_copy(deep=True)
    config.intelligence.opencode.model = "opencode/muse-ember-1.1-free"
    brain = VoiceBrain(config)

    monkeypatch.setattr(
        "jarvis.intelligence.brain.resolve_opencode_cli",
        lambda _config: "opencode",
    )
    monkeypatch.setattr(
        "jarvis.intelligence.brain.subprocess.Popen",
        lambda *args, **kwargs: _FakeProcess(),
    )

    response = brain._opencode_cli("Sistema", "Usuario")
    assert response.text == "Hola desde el CLI."
    assert response.provider == "opencode"
    assert response.first_token_ms >= 0
    assert response.streaming is False
