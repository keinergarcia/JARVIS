from __future__ import annotations

from pathlib import Path

import pytest

from jarvis.safety import PathDenied, PathGuard, RiskTier, SafetyPolicy


def test_blacklist_beats_everything():
    policy = SafetyPolicy()
    decision = policy.evaluate("run_shell", {"command": "rm -rf /"}, declared=RiskTier.SAFE)
    assert decision.tier == RiskTier.BLOCK
    assert decision.allowed is False
    assert decision.needs_approval is False


def test_blacklist_matches_bare_arguments():
    policy = SafetyPolicy()
    decision = policy.evaluate("run_shell", {"command": "format C:"})
    assert decision.allowed is False


def test_ask_requires_approval():
    policy = SafetyPolicy()
    decision = policy.evaluate("write_file", {"path": "a.txt"}, declared=RiskTier.ASK)
    assert decision.allowed is True
    assert decision.needs_approval is True


def test_safe_does_not_require_approval():
    policy = SafetyPolicy()
    decision = policy.evaluate("read_file", {"path": "a.txt"}, declared=RiskTier.SAFE)
    assert decision.allowed is True
    assert decision.needs_approval is False


def test_whitelist_downgrades():
    policy = SafetyPolicy(whitelist=["read_file *"])
    decision = policy.evaluate("read_file", {"path": "a.txt"}, declared=RiskTier.ASK)
    assert decision.tier == RiskTier.SAFE
    assert decision.needs_approval is False


def test_path_guard_contains_and_blocks(tmp_path: Path):
    guard = PathGuard([tmp_path])
    inside = guard.resolve("sub/file.txt", for_write=True)
    assert str(inside).startswith(str(tmp_path.resolve()))

    with pytest.raises(PathDenied):
        guard.resolve("../outside.txt")
    with pytest.raises(PathDenied):
        guard.resolve(".env")
    with pytest.raises(PathDenied):
        guard.resolve("C:\\Windows\\System32\\cmd.exe")


def test_path_guard_requires_existing(tmp_path: Path):
    guard = PathGuard([tmp_path])
    with pytest.raises(FileNotFoundError):
        guard.resolve("missing.txt", must_exist=True)
