from __future__ import annotations

from pathlib import Path

from jarvis.memory.extract import extract_profile_facts, remember_profile_facts
from jarvis.memory.semantic import SemanticMemory


def test_extracts_name_city_and_job():
    facts = extract_profile_facts("Me llamo Rubén, vivo en Madrid y trabajo como ingeniero.")
    keys = {fact["key"] for fact in facts}
    assert "name" in keys
    assert "city" in keys
    assert "job" in keys


def test_ignores_questions_and_third_parties():
    assert extract_profile_facts("¿Cómo te llamas?") == []
    assert extract_profile_facts("Mi amigo dice que vivo en Marte") == []


def test_remembers_extracted_facts(tmp_path: Path):
    memory = SemanticMemory(tmp_path / "memory.db")
    stored = remember_profile_facts(memory, "Prefiero el café sin azúcar.")
    assert stored
    profile = {fact["key"]: fact["value"] for fact in memory.profile("user")}
    assert "preference" in profile
