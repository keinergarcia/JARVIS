from __future__ import annotations

import time
from pathlib import Path

from jarvis.config import load_config

from brain.parsers import parse_file
from brain.service import BrainService


def _config(tmp_path: Path):
    config = load_config(reload=True).model_copy(deep=True)
    config.brain.db_path = str(tmp_path / "brain.db")
    config.brain.sources = []
    config.brain.ingest_existing_voice_turns = False
    config.brain.backup_on_start = False
    return config


def test_brain_text_memory_survives_restart(tmp_path: Path):
    service = BrainService(_config(tmp_path))
    try:
        node = service.ingest_text(
            "JARVIS usa SQLite, FTS5 y un grafo local para recordar proyectos.",
            title="Arquitectura de JARVIS",
            kind="semantic",
            source_id="doc:architecture",
            wait=True,
        )["node"]
        hits = service.search("SQLite FTS5")
        assert hits
        assert any("SQLite" in hit["content"] for hit in hits)
        assert service.context_for("¿Qué usa JARVIS para recordar?").startswith(
            "Memoria recuperada del cerebro local"
        )
    finally:
        service.stop()

    reopened = BrainService(_config(tmp_path))
    try:
        hits = reopened.search("SQLite FTS5")
        assert hits
        assert reopened.node(node["id"]) is not None
    finally:
        reopened.stop()


def test_brain_deduplicates_and_versions_without_overwrite(tmp_path: Path):
    service = BrainService(_config(tmp_path))
    try:
        first = service.ingest_text(
            "Versión uno del recuerdo.",
            source_id="doc:evolving",
            wait=True,
        )["node"]
        same = service.ingest_text(
            "Versión uno del recuerdo.",
            source_id="doc:evolving",
            wait=True,
        )["node"]
        assert first["id"] == same["id"]
        assert same["seen_count"] == 2

        second = service.ingest_text(
            "Versión dos del recuerdo, con un cambio.",
            source_id="doc:evolving",
            wait=True,
        )["node"]
        assert second["version"] == 2
        assert second["supersedes_id"] == first["id"]
        old = service.node(first["id"])
        assert old is not None and old["valid_to"] is not None
        new = service.node(second["id"])
        assert new is not None
        assert len(new["versions"]) == 2
        active = service.search("Versión dos")
        assert active and active[0]["id"] == second["id"]
    finally:
        service.stop()


def test_conversation_extracts_facts_entities_and_relations(tmp_path: Path):
    service = BrainService(_config(tmp_path))
    try:
        result = service.ingest_conversation(
            "Me llamo Keine y estoy desarrollando JARVIS con visión y voz.",
            "Entendido, señor. JARVIS usa SQLite y OpenCode para conversar.",
            source_id="turn:test-1",
            project="JARVIS",
            wait=True,
        )
        node = service.node(result["node_id"])
        assert node is not None
        assert node["kind"] == "episode"
        assert node["entities"]
        assert node["connections"]
        hits = service.search("Keine")
        assert any(hit["kind"] in {"semantic", "entity", "episode"} for hit in hits)
        graph = service.graph(limit=50)
        assert graph["nodes"]
        assert graph["edges"]
        assert any(item["kind"] == "entity" for item in graph["nodes"])
    finally:
        service.stop()


def test_brain_redacts_credentials_but_keeps_content(tmp_path: Path):
    service = BrainService(_config(tmp_path))
    try:
        secret = "sk-" + "a" * 30
        node = service.ingest_text(
            f"Configuración de prueba. api_key={secret} y el resto es una nota técnica.",
            source_id="doc:secret",
            wait=True,
        )["node"]
        assert secret not in node["content"]
        assert "[REDACTED]" in node["content"]
        assert node["metadata"].get("secrets_redacted") is True
    finally:
        service.stop()


def test_document_ingestion_is_incremental(tmp_path: Path):
    docs = tmp_path / "docs"
    docs.mkdir()
    file = docs / "manual.md"
    file.write_text("# Manual\n\nJARVIS BRAIN indexa documentos Markdown y código.", encoding="utf-8")
    config = _config(tmp_path)
    config.brain.sources = [str(docs)]
    service = BrainService(config)
    try:
        result = service.ingest_file(file, wait=True)
        assert result["ok"] is True
        assert result["node"]["kind"] == "document"
        hits = service.search("Markdown código")
        assert hits
        second = service.ingest_file(file, wait=True)
        assert second["node"].get("skipped") is True
        source = service.sources()
        assert any(Path(item["path"]) == file for item in source)
        assert service.projects()
        assert service.timeline()
        assert service.export()["nodes"]
        backup = service.backup()
        assert backup["ok"] is True
        assert Path(backup["path"]).exists()
    finally:
        service.stop()


def test_basic_pdf_text_extraction(tmp_path: Path):
    pdf = tmp_path / "simple.pdf"
    stream = b"BT /F1 12 Tf (Hola PDF local) Tj ET"
    pdf.write_bytes(
        b"%PDF-1.4\n1 0 obj\n<< /Length " + str(len(stream)).encode() + b" >>\nstream\n"
        + stream
        + b"\nendstream\nendobj\n%%EOF"
    )
    parsed = parse_file(pdf)
    assert parsed.ok
    assert "Hola PDF local" in parsed.text


def test_background_worker_imports_voice_turns(tmp_path: Path):
    class FakeVoiceStore:
        def recent_voice_turns(self, limit=8):
            return [
                {"id": "vt_u1", "ts": time.time() - 2, "role": "user", "text": "Me llamo Keine.", "provider": "faster-whisper", "model": "small"},
                {"id": "vt_a1", "ts": time.time() - 1, "role": "assistant", "text": "Encantado, señor.", "provider": "opencode", "model": "modelo"},
            ]

    config = _config(tmp_path)
    config.brain.ingest_existing_voice_turns = True
    config.brain.legacy_turn_limit = 10
    service = BrainService(config, store=FakeVoiceStore())
    try:
        service.start()
        deadline = time.time() + 5
        while time.time() < deadline and service.metrics()["metrics"]["active_nodes"] < 2:
            time.sleep(0.05)
        assert service.metrics()["metrics"]["active_nodes"] >= 2
        hits = service.search("Keine")
        assert hits
    finally:
        service.stop()


def test_feedback_changes_confidence_and_cache(tmp_path: Path):
    service = BrainService(_config(tmp_path))
    try:
        node = service.ingest_text(
            "Recuerdo para feedback.",
            source_id="doc:feedback",
            wait=True,
        )["node"]
        before = service.node(node["id"])["confidence"]
        service.search("feedback")
        result = service.feedback(node["id"], -1, "corregir")
        assert result["confidence"] < before
        assert service.node(node["id"])["feedback"]
        assert service.events()
    finally:
        service.stop()



def test_fts_ranking_prefers_dense_match_over_long_generic_text(tmp_path: Path):
    service = BrainService(_config(tmp_path))
    try:
        # El corpus necesita varios documentos sin el término para que IDF
        # no sea cero y bm25 discrimine de verdad.
        for index in range(6):
            service.ingest_text(
                f"Documento auxiliar {index} sobre otros temas del proyecto.",
                title=f"Auxiliar {index}",
                source_id=f"rank:filler:{index}",
                wait=True,
            )
        dense = service.ingest_text(
            "memoria " * 24,
            title="Recuerdo denso",
            source_id="rank:dense",
            wait=True,
        )["node"]
        service.ingest_text(
            "relleno " * 500 + " memoria",
            title="Texto largo",
            source_id="rank:long",
            wait=True,
        )
        hits = service.search("memoria", limit=5)
        assert hits
        assert hits[0]["id"] == dense["id"]
    finally:
        service.stop()


def test_document_chunks_use_markdown_section_as_title(tmp_path: Path):
    docs = tmp_path / "docs"
    docs.mkdir()
    file = docs / "manual.md"
    file.write_text(
        "# Manual\n\n## Instalación\n\n" + ("Instalación local y requisitos. " * 40)
        + "\n\n## Voz\n\n" + ("La voz usa Piper, Vosk y Silero VAD. " * 40),
        encoding="utf-8",
    )
    config = _config(tmp_path)
    config.brain.sources = [str(docs)]
    config.brain.chunk_chars = 300
    config.brain.chunk_overlap = 0
    service = BrainService(config)
    try:
        result = service.ingest_file(file, wait=True)
        assert result["ok"] is True
        titles = [item["title"] for item in service.search("Piper voz", limit=8)]
        assert any(title.endswith("· Voz") for title in titles), titles
        assert any(title.endswith("· Instalación") for title in titles), titles
    finally:
        service.stop()


def test_repair_fts_removes_orphans_and_reindexes_missing(tmp_path: Path):
    config = _config(tmp_path)
    service = BrainService(config)
    node = service.ingest_text(
        "Recuerdo para reparar el índice.",
        source_id="fts:repair",
        wait=True,
    )["node"]
    service.stop()

    import sqlite3

    path = tmp_path / "brain.db"
    con = sqlite3.connect(str(path))
    con.execute(
        "INSERT INTO brain_fts(node_id,title,summary,content) VALUES (?,?,?,?)",
        ("bnd_orphan", "huérfano", "", ""),
    )
    con.execute("DELETE FROM brain_fts WHERE node_id=?", (node["id"],))
    con.commit()
    con.close()

    reopened = BrainService(config)
    try:
        metrics = reopened.store.metrics()
        assert metrics["fts_orphans"] == 1
        assert metrics["fts_rows"] == metrics["nodes"]
        repaired = reopened.store.repair_fts()
        assert repaired["orphans_removed"] == 1
        assert repaired["missing_added"] == 1
        assert reopened.store.metrics()["fts_orphans"] == 0
        assert reopened.search("reparar")
    finally:
        reopened.stop()


def test_context_deduplicates_sections(tmp_path: Path):
    service = BrainService(_config(tmp_path))
    try:
        service.ingest_text(
            "voz Piper " * 30,
            title="Misma sección",
            source_id="ctx:a",
            wait=True,
        )
        service.ingest_text(
            "voz Vosk " * 30,
            title="Misma sección",
            source_id="ctx:b",
            wait=True,
        )
        context = service.context_for("voz", limit=5)
        assert context.count("Misma sección") == 1
    finally:
        service.stop()


def test_chunk_overlap_does_not_start_mid_word():
    from brain.extract import chunk_text

    chunks = chunk_text("palabra " * 400, max_chars=220, overlap=70)
    assert len(chunks) > 2
    for chunk in chunks[1:]:
        assert chunk.text.split()[0] == "palabra", chunk.text[:60]


def test_snippet_centers_on_query_terms():
    from brain.extract import snippet

    text = ("relleno " * 120) + "la voz usa Silero VAD y Piper " + ("relleno " * 120)
    output = snippet(text, ["voz", "piper"], width=140)
    assert "voz" in output
    assert "Piper" in output
    assert "…" in output
    assert len(output) <= 142
