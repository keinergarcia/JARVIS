"""Risk classification for every tool call.

The order is deliberate and non-negotiable:

1. A blacklist match blocks the call, whatever the tool declares.
2. A whitelist match downgrades the call to ``safe``.
3. Otherwise the tool's own tier is used (``ask`` by default).

Patterns are matched against both ``"<tool> <json args>"`` and the bare
serialized arguments, because users write patterns such as ``"format *"`` or
``"*rm -rf /*"`` without repeating the tool name. Matching is case-insensitive
and uses fnmatch globs.
"""

from __future__ import annotations

import fnmatch
import json
from dataclasses import dataclass
from enum import Enum
from typing import Any, Iterable


class RiskTier(str, Enum):
    SAFE = "safe"
    MONITOR = "monitor"
    ASK = "ask"
    BLOCK = "block"

    @property
    def order(self) -> int:
        return {
            RiskTier.SAFE: 0,
            RiskTier.MONITOR: 1,
            RiskTier.ASK: 2,
            RiskTier.BLOCK: 3,
        }[self]


#: Commands and paths that must never run, even if a tool declares ``safe``.
DEFAULT_BLACKLIST: tuple[str, ...] = (
    # Destructive shell / OS operations.
    "run_shell *rm -rf /*",
    "run_shell *rm -rf ~*",
    "run_shell *format *",
    "run_shell *mkfs*",
    "run_shell *diskpart*",
    "run_shell *bcdedit*",
    "run_shell *shutdown*",
    "run_shell *reboot*",
    "run_shell *del /f /s /q c:\\*",
    # Secret material and system directories.
    "*.ssh*",
    "*.aws*",
    "*.env*",
    "*credentials*",
    "*id_rsa*",
    "*id_ed25519*",
    "*system32*",
    "*program files*",
    "*program files (x86)*",
    "*\\windows\\*",
    # Registry / account destructive operations.
    "run_shell *reg delete*",
    "run_shell *net user*",
    "run_shell *takeown*",
    "run_shell *icacls*",
)

#: Empty by default: a whitelist is a user preference, not a product default.
DEFAULT_WHITELIST: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Decision:
    tier: RiskTier
    allowed: bool
    needs_approval: bool
    reason: str = ""
    matched: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "tier": self.tier.value,
            "allowed": self.allowed,
            "needs_approval": self.needs_approval,
            "reason": self.reason,
            "matched": self.matched,
        }


def _serialize_args(args: dict[str, Any] | None) -> str:
    if not args:
        return ""
    try:
        return json.dumps(args, ensure_ascii=False, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return " ".join(f"{key}={value}" for key, value in args.items())


def _candidates(tool: str, args: dict[str, Any] | None) -> tuple[str, str]:
    serialized = _serialize_args(args)
    command = f"{tool} {serialized}".strip()
    bare = " ".join(
        str(value)
        for value in (args or {}).values()
        if isinstance(value, (str, int, float, bool))
    )
    return command, bare


def _matches(pattern: str, *candidates: str) -> bool:
    pattern = pattern.strip()
    if not pattern:
        return False
    for candidate in candidates:
        if not candidate:
            continue
        if fnmatch.fnmatchcase(candidate.casefold(), pattern.casefold()):
            return True
    return False


class SafetyPolicy:
    """Configurable blacklist/whitelist gate with a per-tool default tier."""

    def __init__(
        self,
        *,
        blacklist: Iterable[str] | None = None,
        whitelist: Iterable[str] | None = None,
        default_tier: RiskTier = RiskTier.ASK,
    ) -> None:
        self.blacklist = list(DEFAULT_BLACKLIST if blacklist is None else blacklist)
        self.whitelist = list(DEFAULT_WHITELIST if whitelist is None else whitelist)
        self.default_tier = default_tier

    def add_blacklist(self, *patterns: str) -> None:
        self.blacklist.extend(pattern for pattern in patterns if pattern.strip())

    def add_whitelist(self, *patterns: str) -> None:
        self.whitelist.extend(pattern for pattern in patterns if pattern.strip())

    def evaluate(
        self,
        tool: str,
        args: dict[str, Any] | None = None,
        *,
        declared: RiskTier = RiskTier.ASK,
    ) -> Decision:
        command, bare = _candidates(tool, args)
        for pattern in self.blacklist:
            if _matches(pattern, command, bare):
                return Decision(
                    tier=RiskTier.BLOCK,
                    allowed=False,
                    needs_approval=False,
                    reason=f"Coincide con la lista negra: {pattern}",
                    matched=pattern,
                )
        for pattern in self.whitelist:
            if _matches(pattern, command, bare):
                return Decision(
                    tier=RiskTier.SAFE,
                    allowed=True,
                    needs_approval=False,
                    reason=f"Coincide con la lista blanca: {pattern}",
                    matched=pattern,
                )
        tier = declared if isinstance(declared, RiskTier) else self.default_tier
        if tier == RiskTier.BLOCK:
            return Decision(
                tier=tier,
                allowed=False,
                needs_approval=False,
                reason="La herramienta está marcada como bloqueada",
            )
        return Decision(
            tier=tier,
            allowed=True,
            needs_approval=tier == RiskTier.ASK,
            reason="" if tier != RiskTier.ASK else "Requiere aprobación humana",
        )

    def snapshot(self) -> dict[str, Any]:
        return {
            "blacklist": list(self.blacklist),
            "whitelist": list(self.whitelist),
            "default_tier": self.default_tier.value,
        }
