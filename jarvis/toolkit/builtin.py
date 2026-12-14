"""Built-in tools available to missions and agents.

Every tool is local, typed and sandboxed. Network access is read-only and
SSRF-checked. Destructive or state-changing tools are ``ask`` and therefore go
through the approval broker; ``write_file`` never leaves the workspace.

Shell execution is intentionally not registered. ``register_shell_tool`` exists
for an explicit opt-in build, but it is never called by default.
"""

from __future__ import annotations

import html
import ipaddress
import json
import os
import platform
import re
import socket
import time
import urllib.parse
from pathlib import Path
from typing import Any

from ..safety.risk import RiskTier
from .registry import ToolContext, ToolRegistry, ToolSpec

_MAX_READ_BYTES = 512_000
_MAX_FETCH_BYTES = 2_000_000
_MAX_TEXT_CHARS = 40_000


def _require_context(context: ToolContext | None) -> ToolContext:
    if context is None:
        raise RuntimeError("Esta herramienta necesita el runtime de JARVIS")
    return context


# --------------------------------------------------------------------------- basics
def _get_time() -> dict[str, Any]:
    now = time.time()
    return {
        "epoch": now,
        "local": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)),
        "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
        "timezone": time.strftime("%Z", time.localtime(now)),
    }


def _system_info() -> dict[str, Any]:
    info: dict[str, Any] = {
        "platform": platform.platform(),
        "system": platform.system(),
        "release": platform.release(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "cpu_count": os.cpu_count(),
        "cwd": os.getcwd(),
    }
    try:
        import psutil

        info["cpu_percent"] = psutil.cpu_percent(interval=0.1)
        memory = psutil.virtual_memory()
        info["memory"] = {
            "total_mb": round(memory.total / 1024 / 1024),
            "available_mb": round(memory.available / 1024 / 1024),
            "percent": memory.percent,
        }
        disk = psutil.disk_usage(str(Path.home().anchor or "C:\\"))
        info["disk"] = {
            "total_gb": round(disk.total / 1024**3, 1),
            "free_gb": round(disk.free / 1024**3, 1),
            "percent": disk.percent,
        }
        info["processes"] = len(psutil.pids())
    except Exception as exc:
        info["psutil_error"] = f"{type(exc).__name__}: {exc}"
    return info


# --------------------------------------------------------------------------- files
def _list_files(
    context: ToolContext | None = None,
    path: str = ".",
    limit: int = 100,
    recursive: bool = False,
) -> dict[str, Any]:
    ctx = _require_context(context)
    target = ctx.paths.resolve(path, must_exist=True)
    if not target.is_dir():
        raise NotADirectoryError(f"No es un directorio: {target}")
    entries: list[dict[str, Any]] = []
    iterator = target.rglob("*") if recursive else target.iterdir()
    for item in iterator:
        try:
            rel = item.relative_to(ctx.paths.primary)
        except ValueError:
            rel = item
        try:
            stat = item.stat()
            entries.append(
                {
                    "path": str(rel).replace(os.sep, "/"),
                    "name": item.name,
                    "dir": item.is_dir(),
                    "size": stat.st_size if item.is_file() else 0,
                    "mtime": stat.st_mtime,
                }
            )
        except OSError:
            continue
        if len(entries) >= max(1, min(int(limit), 500)):
            break
    entries.sort(key=lambda item: (not item["dir"], item["name"].casefold()))
    return {"root": str(ctx.paths.primary), "path": str(target), "entries": entries, "count": len(entries)}


def _read_file(
    context: ToolContext | None = None,
    path: str = "",
    max_bytes: int = 200_000,
) -> dict[str, Any]:
    ctx = _require_context(context)
    target = ctx.paths.resolve(path, must_exist=True)
    if target.is_dir():
        raise IsADirectoryError(f"Es un directorio: {target}")
    limit = max(1, min(int(max_bytes), _MAX_READ_BYTES))
    data = target.read_bytes()[:limit]
    text = data.decode("utf-8", errors="replace")
    return {
        "path": str(target),
        "bytes": len(data),
        "truncated": len(data) >= limit,
        "content": text,
    }


def _write_file(
    context: ToolContext | None = None,
    path: str = "",
    content: str = "",
    overwrite: bool = False,
) -> dict[str, Any]:
    ctx = _require_context(context)
    target = ctx.paths.resolve(path, for_write=True)
    if target.exists() and not overwrite:
        raise FileExistsError(f"Ya existe: {target} (usa overwrite=true)")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(str(content), encoding="utf-8")
    return {
        "path": str(target),
        "bytes": target.stat().st_size,
        "overwritten": bool(overwrite),
    }


# --------------------------------------------------------------------------- memory
def _search_memory(
    context: ToolContext | None = None,
    query: str = "",
    limit: int = 8,
) -> Any:
    ctx = _require_context(context)
    if ctx.memory is None:
        raise RuntimeError("Memoria semántica no disponible")
    return ctx.memory.search(query, limit=limit)


def _remember_fact(
    context: ToolContext | None = None,
    key: str = "",
    value: str = "",
    scope: str = "user",
    importance: float = 0.5,
) -> Any:
    ctx = _require_context(context)
    if ctx.memory is None:
        raise RuntimeError("Memoria semántica no disponible")
    return ctx.memory.remember(
        scope=scope,
        key=key,
        value=value,
        source="tool",
        importance=importance,
    )


def _memory_profile(context: ToolContext | None = None, scope: str = "user", limit: int = 20) -> Any:
    ctx = _require_context(context)
    if ctx.memory is None:
        raise RuntimeError("Memoria semántica no disponible")
    return ctx.memory.profile(scope=scope, limit=limit)


# --------------------------------------------------------------------------- missions
def _create_mission(
    context: ToolContext | None = None,
    goal: str = "",
    title: str = "",
    priority: int = 5,
) -> Any:
    ctx = _require_context(context)
    if ctx.missions is None:
        raise RuntimeError("Motor de misiones no disponible")
    mission = ctx.missions.create(goal, title=title, priority=priority)
    return mission.to_dict()


def _list_missions(
    context: ToolContext | None = None,
    status: str = "",
    limit: int = 20,
) -> Any:
    ctx = _require_context(context)
    if ctx.missions is None:
        raise RuntimeError("Motor de misiones no disponible")
    return ctx.missions.list(status=status or None, limit=limit)


def _mission_status(
    context: ToolContext | None = None,
    mission_id: str = "",
) -> Any:
    ctx = _require_context(context)
    if ctx.missions is None:
        raise RuntimeError("Motor de misiones no disponible")
    return ctx.missions.status(mission_id)


def _next_mission_task(
    context: ToolContext | None = None,
    mission_id: str = "",
) -> Any:
    ctx = _require_context(context)
    if ctx.missions is None:
        raise RuntimeError("Motor de misiones no disponible")
    return ctx.missions.next_action(mission_id)


# --------------------------------------------------------------------------- desktop
def _list_windows(context: ToolContext | None = None, limit: int = 80) -> Any:
    ctx = _require_context(context)
    if ctx.windows is None:
        raise RuntimeError("El runtime no expone ventanas")
    windows = ctx.windows() or []
    return windows[: max(1, min(int(limit), 200))]


def _active_window(context: ToolContext | None = None) -> Any:
    ctx = _require_context(context)
    if ctx.active_window is None:
        raise RuntimeError("El runtime no expone la ventana activa")
    return ctx.active_window()


def _observe_screen(
    context: ToolContext | None = None,
    question: str = "",
) -> Any:
    ctx = _require_context(context)
    if ctx.screen is None:
        raise RuntimeError("El runtime no expone observación de pantalla")
    return ctx.screen(question)


# --------------------------------------------------------------------------- network
def _safe_url(url: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("Solo se permiten URLs http(s)")
    if not parsed.hostname:
        raise ValueError("URL sin host")
    host = parsed.hostname.casefold()
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        raise ValueError("Host local bloqueado")
    try:
        addresses = socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror as exc:
        raise ValueError(f"No se pudo resolver el host: {exc}") from exc
    for item in addresses:
        address = ipaddress.ip_address(item[4][0])
        if (
            address.is_private
            or address.is_loopback
            or address.is_link_local
            or address.is_multicast
            or address.is_reserved
            or address.is_unspecified
        ):
            raise ValueError(f"Dirección privada/reservada bloqueada: {address}")
    return url


def _fetch_url(url: str, max_chars: int = 20_000, timeout: float = 20.0) -> dict[str, Any]:
    import httpx

    current = _safe_url(url)
    with httpx.Client(timeout=httpx.Timeout(timeout, connect=5.0), follow_redirects=False) as client:
        for _ in range(4):
            response = client.get(current, headers={"User-Agent": "JARVIS/0.1 (+local)"})
            if response.status_code in {301, 302, 303, 307, 308}:
                location = response.headers.get("location", "")
                if not location:
                    break
                current = _safe_url(urllib.parse.urljoin(current, location))
                continue
            break
        response.raise_for_status()
        raw = response.content[:_MAX_FETCH_BYTES]
        content_type = response.headers.get("content-type", "")
        text = raw.decode(response.encoding or "utf-8", errors="replace")
        if "html" in content_type.casefold():
            text = _html_to_text(text)
        text = text[: max(1, min(int(max_chars), _MAX_TEXT_CHARS))]
        return {
            "url": current,
            "status": response.status_code,
            "content_type": content_type,
            "text": text,
            "truncated": len(raw) >= _MAX_FETCH_BYTES,
        }


def _html_to_text(value: str) -> str:
    value = re.sub(r"(?is)<(script|style|noscript).*?>.*?</\1>", " ", value)
    value = re.sub(r"(?is)<br\s*/?>", "\n", value)
    value = re.sub(r"(?is)</(p|div|li|h[1-6]|tr)>", "\n", value)
    value = re.sub(r"(?is)<[^>]+>", " ", value)
    value = html.unescape(value)
    value = re.sub(r"[ \t]+", " ", value)
    value = re.sub(r"\n\s*\n+", "\n\n", value)
    return value.strip()


def _research(
    context: ToolContext | None = None,
    question: str = "",
    max_sources: int = 6,
) -> Any:
    ctx = _require_context(context)
    if ctx.research is None:
        raise RuntimeError("El pipeline de investigación no está disponible")
    return ctx.research(question)


def _desktop_action(
    context: ToolContext | None = None,
    action: str = "",
    params: dict[str, Any] | None = None,
) -> Any:
    """Delegate to the existing desktop automation gate.

    The automation layer already owns the human approval, allowlist and audit
    for focus/type/keys/click/scroll/open. This tool only exposes it to agents;
    it does not bypass that gate.
    """
    ctx = _require_context(context)
    if ctx.automation is None:
        raise RuntimeError("Automatización de escritorio no disponible")
    return ctx.automation.request(
        action,
        params or {},
        requested_by=ctx.agent_id or "agent",
        wait=True,
    )


def _computer_use(
    context: ToolContext | None = None,
    goal: str = "",
    max_steps: int = 6,
) -> Any:
    ctx = _require_context(context)
    if ctx.cu is None:
        raise RuntimeError("Computer-use no está disponible")
    return ctx.cu.run(goal)


def _mouse_move(
    context: ToolContext | None = None,
    x: int = 0,
    y: int = 0,
    duration: float = 0.35,
) -> Any:
    ctx = _require_context(context)
    if ctx.mouse is None:
        raise RuntimeError("Control de ratón no disponible")
    return ctx.mouse.move_to(int(x), int(y), duration=float(duration))


# --------------------------------------------------------------------------- registration
def register_builtin_tools(registry: ToolRegistry) -> None:
    registry.register(
        ToolSpec(
            name="get_time",
            description="Hora y fecha actuales del equipo.",
            parameters={"type": "object", "properties": {}},
            handler=_get_time,
            risk=RiskTier.SAFE,
            category="system",
        )
    )
    registry.register(
        ToolSpec(
            name="system_info",
            description="CPU, memoria, disco, procesos y versión de Python.",
            parameters={"type": "object", "properties": {}},
            handler=_system_info,
            risk=RiskTier.SAFE,
            category="system",
        )
    )
    registry.register(
        ToolSpec(
            name="list_files",
            description="Lista archivos y carpetas dentro del espacio de trabajo.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Ruta relativa al workspace."},
                    "limit": {"type": "integer", "default": 100},
                    "recursive": {"type": "boolean", "default": False},
                },
            },
            handler=_list_files,
            risk=RiskTier.SAFE,
            category="files",
        )
    )
    registry.register(
        ToolSpec(
            name="read_file",
            description="Lee un archivo de texto del espacio de trabajo.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "max_bytes": {"type": "integer", "default": 200000},
                },
                "required": ["path"],
            },
            handler=_read_file,
            risk=RiskTier.SAFE,
            category="files",
            required=("path",),
        )
    )
    registry.register(
        ToolSpec(
            name="write_file",
            description="Escribe un archivo de texto dentro del workspace. Requiere aprobación.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                    "overwrite": {"type": "boolean", "default": False},
                },
                "required": ["path", "content"],
            },
            handler=_write_file,
            risk=RiskTier.ASK,
            category="files",
            required=("path", "content"),
        )
    )
    registry.register(
        ToolSpec(
            name="search_memory",
            description="Busca hechos y episodios relevantes en la memoria híbrida.",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "limit": {"type": "integer", "default": 8},
                },
                "required": ["query"],
            },
            handler=_search_memory,
            risk=RiskTier.SAFE,
            category="memory",
            required=("query",),
        )
    )
    registry.register(
        ToolSpec(
            name="remember_fact",
            description="Guarda un hecho duradero sobre el usuario o el proyecto.",
            parameters={
                "type": "object",
                "properties": {
                    "key": {"type": "string"},
                    "value": {"type": "string"},
                    "scope": {"type": "string", "default": "user"},
                    "importance": {"type": "number", "default": 0.5},
                },
                "required": ["key", "value"],
            },
            handler=_remember_fact,
            risk=RiskTier.MONITOR,
            category="memory",
            required=("key", "value"),
        )
    )
    registry.register(
        ToolSpec(
            name="memory_profile",
            description="Devuelve el perfil de memoria activo de un ámbito.",
            parameters={
                "type": "object",
                "properties": {
                    "scope": {"type": "string", "default": "user"},
                    "limit": {"type": "integer", "default": 20},
                },
            },
            handler=_memory_profile,
            risk=RiskTier.SAFE,
            category="memory",
        )
    )
    registry.register(
        ToolSpec(
            name="create_mission",
            description="Crea una misión persistente con plan y presupuesto.",
            parameters={
                "type": "object",
                "properties": {
                    "goal": {"type": "string"},
                    "title": {"type": "string"},
                    "priority": {"type": "integer", "default": 5},
                },
                "required": ["goal"],
            },
            handler=_create_mission,
            risk=RiskTier.MONITOR,
            category="missions",
            required=("goal",),
        )
    )
    registry.register(
        ToolSpec(
            name="list_missions",
            description="Lista misiones persistentes y su estado.",
            parameters={
                "type": "object",
                "properties": {
                    "status": {"type": "string"},
                    "limit": {"type": "integer", "default": 20},
                },
            },
            handler=_list_missions,
            risk=RiskTier.SAFE,
            category="missions",
        )
    )
    registry.register(
        ToolSpec(
            name="mission_status",
            description="Estado detallado de una misión, sus tareas y eventos.",
            parameters={
                "type": "object",
                "properties": {"mission_id": {"type": "string"}},
                "required": ["mission_id"],
            },
            handler=_mission_status,
            risk=RiskTier.SAFE,
            category="missions",
            required=("mission_id",),
        )
    )
    registry.register(
        ToolSpec(
            name="next_mission_task",
            description="Siguiente tarea ejecutable de una misión, sin ejecutarla.",
            parameters={
                "type": "object",
                "properties": {"mission_id": {"type": "string"}},
                "required": ["mission_id"],
            },
            handler=_next_mission_task,
            risk=RiskTier.SAFE,
            category="missions",
            required=("mission_id",),
        )
    )
    registry.register(
        ToolSpec(
            name="list_windows",
            description="Lista las ventanas abiertas del escritorio.",
            parameters={
                "type": "object",
                "properties": {"limit": {"type": "integer", "default": 80}},
            },
            handler=_list_windows,
            risk=RiskTier.SAFE,
            category="desktop",
        )
    )
    registry.register(
        ToolSpec(
            name="active_window",
            description="Ventana activa, proceso y PID.",
            parameters={"type": "object", "properties": {}},
            handler=_active_window,
            risk=RiskTier.SAFE,
            category="desktop",
        )
    )
    registry.register(
        ToolSpec(
            name="observe_screen",
            description="Captura y describe la pantalla actual con OCR/UIA/VLM.",
            parameters={
                "type": "object",
                "properties": {"question": {"type": "string"}},
            },
            handler=_observe_screen,
            risk=RiskTier.SAFE,
            category="desktop",
            timeout_s=120.0,
        )
    )
    registry.register(
        ToolSpec(
            name="desktop_action",
            description=(
                "Ejecuta una acción de escritorio permitida (focus_window, type_text, "
                "send_keys, click, scroll, open_app, open_url, click_text). Usa el "
                "sistema de aprobación y la allowlist ya existentes."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "action": {"type": "string"},
                    "params": {"type": "object", "default": {}},
                },
                "required": ["action"],
            },
            handler=_desktop_action,
            risk=RiskTier.MONITOR,
            category="desktop",
            required=("action",),
            timeout_s=120.0,
        )
    )
    registry.register(
        ToolSpec(
            name="computer_use",
            description=(
                "Bucle local perceive-act-verify: observa la pantalla, elige una acción, "
                "la ejecuta con aprobación y comprueba el resultado. Sin shell."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "goal": {"type": "string"},
                    "max_steps": {"type": "integer", "default": 6},
                },
                "required": ["goal"],
            },
            handler=_computer_use,
            risk=RiskTier.MONITOR,
            category="desktop",
            required=("goal",),
            timeout_s=240.0,
        )
    )
    registry.register(
        ToolSpec(
            name="mouse_move",
            description=(
                "Mueve el cursor de forma suave y humanizada hasta una coordenada. "
                "Requiere activar el control de ratón en el dashboard."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "x": {"type": "integer"},
                    "y": {"type": "integer"},
                    "duration": {"type": "number", "default": 0.35},
                },
                "required": ["x", "y"],
            },
            handler=_mouse_move,
            risk=RiskTier.MONITOR,
            category="desktop",
            required=("x", "y"),
            timeout_s=10.0,
        )
    )
    registry.register(
        ToolSpec(
            name="fetch_url",
            description="Descarga una página http(s) pública, con protección SSRF.",
            parameters={
                "type": "object",
                "properties": {
                    "url": {"type": "string"},
                    "max_chars": {"type": "integer", "default": 20000},
                },
                "required": ["url"],
            },
            handler=_fetch_url,
            risk=RiskTier.SAFE,
            category="web",
            required=("url",),
            timeout_s=30.0,
        )
    )
    registry.register(
        ToolSpec(
            name="research",
            description="Investiga una pregunta, lee fuentes y verifica citas.",
            parameters={
                "type": "object",
                "properties": {
                    "question": {"type": "string"},
                    "max_sources": {"type": "integer", "default": 6},
                },
                "required": ["question"],
            },
            handler=_research,
            risk=RiskTier.MONITOR,
            category="web",
            required=("question",),
            timeout_s=180.0,
        )
    )


def register_shell_tool(registry: ToolRegistry) -> None:
    """Explicit opt-in power tool. Never called by default."""

    def _run_shell(command: str = "", timeout: float = 30.0) -> dict[str, Any]:
        import subprocess

        completed = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
            capture_output=True,
            text=True,
            timeout=min(max(float(timeout), 1.0), 120.0),
            shell=False,
        )
        return {
            "returncode": completed.returncode,
            "stdout": completed.stdout[-20_000:],
            "stderr": completed.stderr[-8_000:],
        }

    registry.register(
        ToolSpec(
            name="run_shell",
            description="Ejecuta PowerShell. Herramienta de alto riesgo, solo opt-in.",
            parameters={
                "type": "object",
                "properties": {
                    "command": {"type": "string"},
                    "timeout": {"type": "number", "default": 30},
                },
                "required": ["command"],
            },
            handler=_run_shell,
            risk=RiskTier.BLOCK,
            category="power",
            required=("command",),
            timeout_s=130.0,
        )
    )
