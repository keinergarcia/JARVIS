"""Path containment for every file tool.

Two independent checks:

1. The resolved path must live under one of the allowed roots.
2. It must not match a blocked pattern (secrets, system directories).

Symlinks are resolved before the check, so a link inside the workspace cannot
escape it. Relative paths resolve against the first root (the agent workspace).
"""

from __future__ import annotations

import fnmatch
import os
from pathlib import Path
from typing import Iterable

BLOCKED_NAMES: tuple[str, ...] = (
    "*.env",
    "*.env.*",
    "*credentials*",
    "*token*.json",
    "*secret*",
    "id_rsa*",
    "id_ed25519*",
    "*.pem",
    "*.pfx",
    "ntuser.dat",
)

BLOCKED_PATH_PARTS: tuple[str, ...] = (
    ".ssh",
    ".aws",
    ".gnupg",
    "system32",
    "program files",
    "program files (x86)",
    "windows",
)


class PathDenied(PermissionError):
    """Raised when a path escapes the sandbox or matches a blocked pattern."""


class PathGuard:
    def __init__(
        self,
        roots: Iterable[Path | str],
        *,
        blocked_names: Iterable[str] | None = None,
        blocked_parts: Iterable[str] | None = None,
    ) -> None:
        resolved: list[Path] = []
        for root in roots:
            path = Path(root).expanduser().resolve()
            path.mkdir(parents=True, exist_ok=True)
            resolved.append(path)
        if not resolved:
            raise ValueError("PathGuard necesita al menos una raíz")
        self.roots = tuple(resolved)
        self.blocked_names = tuple(BLOCKED_NAMES if blocked_names is None else blocked_names)
        self.blocked_parts = tuple(
            part.casefold() for part in (BLOCKED_PATH_PARTS if blocked_parts is None else blocked_parts)
        )

    @property
    def primary(self) -> Path:
        return self.roots[0]

    def resolve(
        self,
        value: str | Path,
        *,
        must_exist: bool = False,
        for_write: bool = False,
    ) -> Path:
        raw = Path(value).expanduser()
        if not raw.is_absolute():
            raw = self.primary / raw
        try:
            resolved = raw.resolve(strict=False)
        except OSError as exc:
            raise PathDenied(f"Ruta inválida: {value} ({exc})") from exc

        name = resolved.name.casefold()
        if any(fnmatch.fnmatchcase(name, pattern.casefold()) for pattern in self.blocked_names):
            raise PathDenied(f"Nombre de archivo bloqueado por seguridad: {resolved.name}")

        parts = {part.casefold() for part in resolved.parts}
        for blocked in self.blocked_parts:
            if blocked in parts:
                raise PathDenied(f"Directorio bloqueado por seguridad: {blocked}")

        inside = False
        for root in self.roots:
            try:
                resolved.relative_to(root)
                inside = True
                break
            except ValueError:
                continue
        if not inside:
            roots = ", ".join(str(root) for root in self.roots)
            raise PathDenied(f"La ruta {resolved} está fuera del espacio permitido ({roots})")

        if must_exist and not resolved.exists():
            raise FileNotFoundError(f"No existe: {resolved}")
        if for_write and resolved.exists() and resolved.is_dir():
            raise IsADirectoryError(f"Es un directorio: {resolved}")
        return resolved

    def relative(self, value: str | Path) -> str:
        resolved = self.resolve(value)
        for root in self.roots:
            try:
                return str(resolved.relative_to(root)).replace(os.sep, "/")
            except ValueError:
                continue
        return str(resolved)
