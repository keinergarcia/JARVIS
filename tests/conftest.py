from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _isolate_jarvis_memory(tmp_path, monkeypatch):
    """Nunca escribir turnos, eventos ni OCR de prueba en la memoria real.

    Varias pruebas construyen JarvisRuntime o MemoryStore sin ruta explícita.
    Sin este aislamiento, frases falsas ("abre la calculadora") acababan en
    data/jarvis.db y contaminaban el historial que usa el cerebro de voz.
    """
    monkeypatch.setattr("jarvis.memory.store.DATA_DIR", tmp_path)
    # SemanticMemory usa su propio módulo y también debe quedar aislada.
    monkeypatch.setattr("jarvis.memory.semantic.DATA_DIR", tmp_path)
    # JARVIS BRAIN posee su propia base; en pruebas también debe vivir en tmp.
    monkeypatch.setattr("brain.service.ROOT", tmp_path)
