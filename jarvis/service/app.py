from __future__ import annotations

import asyncio
import os
import secrets
import subprocess
import sys
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import Body, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ..automation.actions import DesktopAutomation
from ..config import ROOT, JarvisConfig, ensure_token, load_config, save_config
from ..events import Event
from ..intelligence.gateway import ModelGateway, providers_from_config
from ..logging_setup import get_logger
from ..model_catalog import CHAT_MODELS, DEFAULT_CHAT_MODEL, LOCAL_CHAT_MODEL, PROBE_MAX_SECONDS, get_chat_model
from ..mouse import MouseDisabled
from .. import providers as provider_registry
from .. import secretstore
from ..util import truncate
from .runtime import JarvisRuntime

try:
    from brain.api import router as brain_router
except Exception:  # pragma: no cover - el cerebro es opcional
    brain_router = None

log = get_logger("api")
DASHBOARD_DIR = ROOT / "dashboard"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]", "testclient", "testserver"}


class AnalyzeRequest(BaseModel):
    question: str | None = None
    monitor: int | None = None
    provider: str = "auto"
    concise: bool = False


class MuteRequest(BaseModel):
    muted: bool


class SpeakRequest(BaseModel):
    text: str = Field(min_length=1)
    wait: bool = False


class ListenRequest(BaseModel):
    timeout: float = Field(default=20.0, ge=3.0, le=60.0)


class InputDeviceRequest(BaseModel):
    device: str | int | None = None


class ModelSelectRequest(BaseModel):
    model: str = Field(min_length=3, max_length=200)


class ModelEnsureRequest(BaseModel):
    model: str = Field(min_length=1, max_length=300)
    kind: str = "llm"


class ProviderKeyRequest(BaseModel):
    api_key: str = Field(min_length=8, max_length=400)
    model: str = ""
    base_url: str = ""


class ProviderUseRequest(BaseModel):
    model: str = ""


class ProviderDetectRequest(BaseModel):
    api_key: str = ""
    base_url: str = ""
    model: str = ""


class ProviderAddRequest(BaseModel):
    api_key: str = Field(min_length=8, max_length=400)
    label: str = ""
    protocol: str = "openai"
    base_url: str = Field(min_length=8, max_length=500)
    model: str = Field(min_length=1, max_length=200)
    tags: list[str] = Field(default_factory=list)
    priority: int = Field(default=50, ge=1, le=100)


class ActionRequestModel(BaseModel):
    action: str
    params: dict[str, Any] = Field(default_factory=dict)
    wait: bool = True
    requested_by: str = "mcp"


class MissionCreateRequest(BaseModel):
    goal: str = Field(min_length=1, max_length=4000)
    title: str = ""
    priority: int = Field(default=5, ge=1, le=10)
    acceptance: str = ""
    start: bool = False
    plan: list[dict[str, Any]] | None = None
    budget: dict[str, Any] | None = None


class MissionRunRequest(BaseModel):
    max_steps: int | None = Field(default=None, ge=1, le=100)


class AgentCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    role: str = ""
    instructions: str = ""
    tools: list[str] = Field(default_factory=list)
    budget: dict[str, Any] = Field(default_factory=dict)
    memory_scope: str = ""


class AgentRunRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=8000)
    max_steps: int | None = Field(default=None, ge=1, le=20)


class TeamRunRequest(BaseModel):
    goal: str = Field(min_length=1, max_length=4000)
    members: list[str] = Field(default_factory=list)


class ComputerUseRequest(BaseModel):
    goal: str = Field(min_length=3, max_length=2000)
    max_steps: int = Field(default=6, ge=1, le=12)


class MouseEnableRequest(BaseModel):
    enabled: bool
    confirm: bool = False


class MouseMoveRequest(BaseModel):
    x: int
    y: int
    duration: float = Field(default=0.35, ge=0.02, le=2.0)


class MemoryRememberRequest(BaseModel):
    scope: str = "user"
    key: str = Field(min_length=1, max_length=200)
    value: str = Field(min_length=1, max_length=8000)
    importance: float = Field(default=0.5, ge=0.0, le=1.0)


class MemorySearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    scope: str | None = None
    limit: int = Field(default=8, ge=1, le=50)


class ApprovalDecisionRequest(BaseModel):
    approved: bool


class ResearchRequest(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    max_sources: int = Field(default=6, ge=1, le=12)


class RoutineCreateRequest(BaseModel):
    agent_id: str
    name: str
    prompt: str = Field(min_length=1, max_length=4000)
    every_seconds: int | None = Field(default=None, ge=30, le=86400)
    at_time: str = ""


class PrivacyPatch(BaseModel):
    cloud_images: bool | None = None
    allow_desktop_actions: bool | None = None
    retention_days: int | None = Field(default=None, ge=1, le=365)
    exact_keyword_fallback: bool | None = None
    confirm: bool = False


class VisionPatch(BaseModel):
    provider: Literal["auto", "local", "opencode"] | None = None
    cloud_images: bool | None = None
    load_local: bool | None = None
    unload_local: bool | None = None
    confirm: bool = False


def _is_local_host(host: str) -> bool:
    return host.split(":")[0].strip().casefold() in LOCAL_HOSTS


_PROVIDER_LABELS = {
    "gemini": "Google Gemini",
    "openrouter": "OpenRouter",
}


def _provider_settings(config: JarvisConfig, provider: str) -> Any:
    if provider == "gemini":
        return config.intelligence.gemini
    if provider == "openrouter":
        return config.intelligence.openrouter
    raise KeyError(f"Proveedor no soportado: {provider}")


def _provider_info(config: JarvisConfig, provider: str) -> dict[str, Any]:
    settings = _provider_settings(config, provider)
    secret_name = f"{provider}_api_key"
    return {
        "id": provider,
        "label": _PROVIDER_LABELS.get(provider, provider),
        "enabled": bool(settings.enabled),
        "model": settings.model,
        "base_url": settings.base_url,
        "api_key_env": settings.api_key_env,
        "key_configured": secretstore.has(secret_name),
        "key_masked": secretstore.masked(secret_name),
        "current": config.intelligence.provider == provider,
    }


def _probe_chat_model(config: JarvisConfig) -> tuple[bool, str, str]:
    """Prueba real y breve antes de dejar un modelo seleccionado.

    FASE 2: si el servicio HTTP local está disponible, la prueba usa
    ``generate/text`` (sin sesión). Si el servicio no responde, se conserva el
    CLI como fallback. Un error HTTP real (por ejemplo rate limit) no crea una
    sesión de consuelo: se devuelve el error tal cual.
    """
    from ..intelligence.brain import VoiceBrain
    from ..intelligence.opencode_http import (
        OpenCodeHTTPClient,
        OpenCodeHTTPError,
        discover_service,
    )

    started = time.perf_counter()
    settings = config.intelligence.opencode
    if config.intelligence.provider == "opencode" and settings.probe_via_http:
        try:
            service = discover_service(
                cli_path=settings.cli_path,
                base_url=settings.http_base_url,
            )
            if service is not None:
                client = OpenCodeHTTPClient(
                    service.url,
                    password=service.password,
                    timeout=settings.http_timeout_seconds,
                    event_timeout=settings.http_event_timeout_seconds,
                )
                try:
                    text = client.generate_text(
                        "Responde solo: operativo.",
                        model=settings.model,
                    )
                finally:
                    client.close()
                elapsed = time.perf_counter() - started
                if elapsed > PROBE_MAX_SECONDS:
                    return (
                        False,
                        "",
                        f"El modelo tardó {elapsed:.1f}s; máximo {PROBE_MAX_SECONDS:.0f}s",
                    )
                if not text:
                    return False, "", "El modelo devolvió una respuesta vacía"
                return True, text, ""
        except OpenCodeHTTPError as exc:
            return False, "", f"OpenCode HTTP: {exc}"
        except Exception as exc:
            log.warning("probe HTTP no disponible; se usa CLI: %s", exc)

    try:
        brain = VoiceBrain(config)
        if config.intelligence.provider == "lmstudio":
            result = brain._lmstudio("Responde solo: operativo.", "Prueba breve de modelo.")
        else:
            result = brain._opencode("Responde solo: operativo.", "Prueba breve de modelo.")
    except Exception as exc:
        return False, "", f"{type(exc).__name__}: {exc}"
    elapsed = time.perf_counter() - started
    if elapsed > PROBE_MAX_SECONDS:
        return False, "", f"El modelo tardó {elapsed:.1f}s; máximo {PROBE_MAX_SECONDS:.0f}s"
    if result.error:
        return False, result.text or "", result.error
    if not result.text:
        return False, "", "El modelo devolvió una respuesta vacía"
    return True, result.text, ""


def create_app(config: JarvisConfig | None = None) -> FastAPI:
    cfg = config or load_config()
    token = ensure_token()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.config = cfg
        app.state.token = token
        app.state.runtime = JarvisRuntime(cfg)
        app.state.runtime.bus.bind_loop(asyncio.get_running_loop())
        app.state.stop_requested = False
        app.state.overlay = None
        try:
            app.state.runtime.start()
        except Exception as exc:
            log.error("runtime no arrancó completamente: %s", exc)
            app.state.runtime.bus.publish(
                Event(type="system.error", summary=f"Arranque parcial: {exc}", severity="error")
            )
        if cfg.dashboard.enabled and cfg.dashboard.overlay:
            try:
                from .overlay import StatusOverlay

                overlay = StatusOverlay(
                    app.state.runtime,
                    f"http://{cfg.server.host}:{cfg.server.port}/dashboard",
                )
                overlay.start()
                app.state.overlay = overlay
            except Exception as exc:
                log.warning("overlay no iniciado: %s", exc)
        try:
            yield
        finally:
            if app.state.overlay is not None:
                try:
                    app.state.overlay.stop()
                except Exception:
                    pass
            try:
                app.state.runtime.shutdown()
            except Exception:
                pass

    app = FastAPI(title="JARVIS Local API", version="0.1.0", lifespan=lifespan)
    app.state.config = cfg
    app.state.token = token
    if brain_router is not None:
        app.include_router(brain_router)

    if DASHBOARD_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(DASHBOARD_DIR)), name="static")

    @app.middleware("http")
    async def security_middleware(request: Request, call_next):
        host = request.headers.get("host", "")
        if not _is_local_host(host):
            return JSONResponse({"error": "Host no permitido"}, status_code=403)
        path = request.url.path
        if getattr(app.state, "stop_requested", False) and path not in {"/health", "/"}:
            return JSONResponse({"error": "JARVIS se está deteniendo"}, status_code=503)
        public = path in {"/health", "/", "/dashboard", "/brain", "/favicon.ico"} or path.startswith("/static/")
        if not public:
            provided = request.headers.get("x-jarvis-token", "") or request.query_params.get("token", "")
            if not secrets.compare_digest(provided, app.state.token):
                return JSONResponse({"error": "No autorizado"}, status_code=401)
        response = await call_next(request)
        response.headers.setdefault("Cache-Control", "no-store")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data: blob:; connect-src 'self' ws://127.0.0.1:* ws://localhost:*; "
            "style-src 'self' 'unsafe-inline'; script-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
        )
        return response

    def runtime() -> JarvisRuntime:
        return app.state.runtime

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {"ok": True, "name": cfg.name, "service": "jarvis", "version": "0.1.0"}

    @app.get("/favicon.ico")
    async def favicon() -> Response:
        return Response(status_code=204)

    def dashboard_html() -> str:
        index = DASHBOARD_DIR / "index.html"
        if not index.exists():
            return "<h1>JARVIS</h1><p>Dashboard no instalado.</p>"
        html = index.read_text(encoding="utf-8")
        return html.replace("__JARVIS_TOKEN__", app.state.token).replace(
            "__JARVIS_REFRESH_MS__", str(cfg.dashboard.refresh_ms)
        )

    @app.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        return HTMLResponse(dashboard_html())

    @app.get("/dashboard", response_class=HTMLResponse)
    async def dashboard() -> HTMLResponse:
        return HTMLResponse(dashboard_html())

    def brain_html() -> str:
        page = DASHBOARD_DIR / "brain.html"
        if not page.exists():
            return "<h1>JARVIS BRAIN 3D</h1><p>Interfaz no instalada.</p>"
        html = page.read_text(encoding="utf-8")
        return html.replace("__JARVIS_TOKEN__", app.state.token).replace(
            "__JARVIS_REFRESH_MS__", str(cfg.dashboard.refresh_ms)
        )

    @app.get("/brain", response_class=HTMLResponse)
    async def brain_page() -> HTMLResponse:
        return HTMLResponse(brain_html())

    @app.get("/api/status")
    async def api_status() -> dict[str, Any]:
        data = runtime().status()
        overlay = getattr(app.state, "overlay", None)
        data["overlay"] = {
            "enabled": bool(cfg.dashboard.enabled and cfg.dashboard.overlay),
            "available": bool(overlay and overlay.available),
        }
        return data

    @app.get("/api/maintenance")
    async def api_maintenance() -> dict[str, Any]:
        return runtime().maintenance_status()

    @app.post("/api/maintenance/cleanup")
    async def api_maintenance_cleanup() -> dict[str, Any]:
        return await asyncio.to_thread(runtime().run_maintenance, True)

    @app.get("/api/state")
    async def api_state(events: int = 20) -> dict[str, Any]:
        return await runtime().screen_state(include_events=max(1, min(events, 100)))

    @app.get("/api/monitors")
    async def api_monitors() -> dict[str, Any]:
        return {"monitors": [m.to_dict() for m in runtime().capture.selected_monitors()]}

    @app.get("/api/active-window")
    async def api_active_window() -> dict[str, Any]:
        from ..perception.windows import active_window

        window = active_window()
        return {"active_window": window.to_dict() if window else None}

    @app.get("/api/frame")
    async def api_frame(monitor: int | None = None, fresh: bool = False) -> Response:
        frame = await asyncio.to_thread(runtime().latest_frame, monitor, fresh)
        if frame is None:
            raise HTTPException(status_code=404, detail="No hay fotograma disponible")
        return Response(
            content=frame.jpeg,
            media_type="image/jpeg",
            headers={
                "X-JARVIS-Frame-Id": frame.id,
                "X-JARVIS-Monitor": str(frame.monitor_index),
            },
        )

    @app.get("/api/stream")
    async def api_stream(request: Request, monitor: int | None = None) -> StreamingResponse:
        """Live MJPEG preview from the frame ring buffer.

        The stream reads only frames already stored in memory and never
        forces a capture while observation is paused, so an open dashboard
        does not keep the screen recorder awake.
        """
        boundary = "jarvisframe"

        async def frames():
            last_id = ""
            while True:
                if await request.is_disconnected():
                    break
                if not runtime().observation_status().get("active"):
                    await asyncio.sleep(0.5)
                    continue
                monitor_index = monitor if monitor is not None else runtime().preferred_monitor()
                frame = runtime().frame_buffer.latest(monitor_index)
                if frame is not None and frame.id != last_id:
                    last_id = frame.id
                    header = (
                        f"--{boundary}\r\n"
                        "Content-Type: image/jpeg\r\n"
                        f"Content-Length: {len(frame.jpeg)}\r\n"
                        f"X-JARVIS-Frame-Id: {frame.id}\r\n"
                        f"X-JARVIS-Monitor: {frame.monitor_index}\r\n"
                        "\r\n"
                    ).encode("ascii")
                    yield header + frame.jpeg + b"\r\n"
                await asyncio.sleep(0.01)

        return StreamingResponse(
            frames(),
            media_type=f"multipart/x-mixed-replace; boundary={boundary}",
            headers={
                "Cache-Control": "no-store",
                "X-Accel-Buffering": "no",
                "Connection": "keep-alive",
            },
        )

    @app.get("/api/thumbnail")
    async def api_thumbnail(monitor: int | None = None) -> Response:
        frame = await asyncio.to_thread(runtime().latest_frame, monitor, False)
        if frame is None or not frame.thumbnail:
            raise HTTPException(status_code=404, detail="No hay miniatura disponible")
        return Response(content=frame.thumbnail, media_type="image/jpeg")

    @app.get("/api/ocr")
    async def api_ocr(monitor: int | None = None, fresh: bool = True) -> dict[str, Any]:
        return await runtime().screen_text(monitor, fresh=fresh, store=True)

    @app.get("/api/uia")
    async def api_uia(monitor: int | None = None) -> dict[str, Any]:
        return await runtime().uia_now(monitor)

    @app.get("/api/history")
    async def api_history(
        q: str | None = None,
        limit: int = 20,
        since_seconds: float | None = None,
        monitor: int | None = None,
    ) -> dict[str, Any]:
        runtime_ = runtime()
        since = time.time() - since_seconds if since_seconds else None
        if q:
            results = runtime_.store.search_visual(q, since=since, limit=limit)
        else:
            results = runtime_.store.recent_events(limit=limit, since=since)
        return {"query": q or "", "results": results}

    @app.get("/api/events")
    async def api_events(limit: int = 50, since_seconds: float | None = None) -> dict[str, Any]:
        since = time.time() - since_seconds if since_seconds else None
        return {"events": runtime().store.recent_events(limit=limit, since=since)}

    @app.post("/api/analyze")
    async def api_analyze(body: AnalyzeRequest) -> dict[str, Any]:
        return await runtime().analyze_screen(
            body.question, body.monitor, body.provider, body.concise
        )

    @app.post("/api/observation/start")
    async def api_obs_start() -> dict[str, Any]:
        return await asyncio.to_thread(runtime().start_observation)

    @app.post("/api/observation/stop")
    async def api_obs_stop() -> dict[str, Any]:
        return await asyncio.to_thread(runtime().stop_observation)

    @app.get("/api/voice/status")
    async def api_voice_status() -> dict[str, Any]:
        return runtime().voice_status()

    @app.get("/api/voice/input-devices")
    async def api_voice_input_devices() -> dict[str, Any]:
        runtime_ = runtime()
        if runtime_.voice is not None:
            devices = await asyncio.to_thread(runtime_.voice.input_devices)
            return {
                "ok": True,
                "current": runtime_.voice.config.voice.input_device,
                "microphone": runtime_.voice.mic.status(),
                "devices": devices,
            }
        from ..voice.audio import available_input_devices

        devices = await asyncio.to_thread(available_input_devices, cfg.voice.input_device)
        return {
            "ok": True,
            "current": cfg.voice.input_device,
            "microphone": None,
            "devices": devices,
        }

    @app.post("/api/voice/input-device")
    async def api_voice_input_device(body: InputDeviceRequest) -> dict[str, Any]:
        runtime_ = runtime()
        if runtime_.voice is None:
            raise HTTPException(status_code=503, detail="Voz no inicializada")
        result = await asyncio.to_thread(runtime_.voice.set_input_device, body.device)
        if not result.get("ok"):
            raise HTTPException(
                status_code=400,
                detail=result.get("error", "No se pudo cambiar el micrófono"),
            )
        cfg.voice.input_device = result.get("input_device")
        runtime_.voice.config = cfg
        runtime_.config = cfg
        save_config(cfg)
        return result

    @app.post("/api/voice/mute")
    async def api_voice_mute(body: MuteRequest) -> dict[str, Any]:
        if runtime().voice is None:
            raise HTTPException(status_code=503, detail="Voz no inicializada")
        return await asyncio.to_thread(runtime().voice.mute, body.muted)

    @app.post("/api/voice/enable")
    async def api_voice_enable() -> dict[str, Any]:
        runtime_ = runtime()
        cfg.voice.enabled = True
        save_config(cfg)
        runtime_.config = cfg
        return await asyncio.to_thread(runtime_.enable_voice)

    @app.post("/api/voice/speak")
    async def api_voice_speak(body: SpeakRequest) -> dict[str, Any]:
        if runtime().voice is None:
            raise HTTPException(status_code=503, detail="Voz no inicializada")
        if body.wait:
            return await asyncio.to_thread(runtime().voice.speak, body.text, True)
        return await asyncio.to_thread(runtime().voice.speak, body.text, False)

    @app.post("/api/voice/listen")
    async def api_voice_listen(body: ListenRequest) -> dict[str, Any]:
        if runtime().voice is None:
            raise HTTPException(status_code=503, detail="Voz no inicializada")
        return await asyncio.to_thread(runtime().voice.listen_once, body.timeout)

    @app.post("/api/voice/stop")
    async def api_voice_stop() -> dict[str, Any]:
        if runtime().voice is None:
            raise HTTPException(status_code=503, detail="Voz no inicializada")
        return await asyncio.to_thread(runtime().voice.stop_speaking)

    @app.get("/api/audio/devices")
    async def api_audio_devices() -> dict[str, Any]:
        from ..voice.audio import list_audio_devices

        return list_audio_devices()

    @app.get("/api/providers")
    async def api_providers() -> dict[str, Any]:
        custom = [
            {**record.to_public(), "current": cfg.intelligence.provider == record.id}
            for record in provider_registry.list_providers()
        ]
        return {
            "current": cfg.intelligence.provider,
            "providers": [
                _provider_info(cfg, provider) for provider in ("gemini", "openrouter")
            ] + custom,
        }

    @app.post("/api/providers/detect")
    async def api_provider_detect(body: ProviderDetectRequest) -> dict[str, Any]:
        return provider_registry.detect(
            body.api_key,
            base_url=body.base_url,
            model=body.model,
        )

    @app.post("/api/providers/custom")
    async def api_provider_add(body: ProviderAddRequest) -> dict[str, Any]:
        runtime_ = runtime()
        try:
            record = provider_registry.add_provider(
                label=body.label,
                protocol=body.protocol,
                base_url=body.base_url,
                model=body.model,
                api_key=body.api_key,
                tags=body.tags,
                priority=body.priority,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        cfg.intelligence.provider = record.id
        save_config(cfg)
        runtime_.config = cfg
        runtime_.reload_gateway()
        if runtime_.voice is not None and getattr(runtime_.voice, "brain", None) is not None:
            runtime_.voice.brain.config = cfg
        return {"ok": True, "provider": record.to_public()}

    @app.delete("/api/providers/custom/{provider_id}")
    async def api_provider_delete(provider_id: str) -> dict[str, Any]:
        runtime_ = runtime()
        if not provider_registry.delete_provider(provider_id):
            raise HTTPException(status_code=404, detail="Proveedor no encontrado")
        if cfg.intelligence.provider == provider_id:
            cfg.intelligence.provider = "lmstudio"
        save_config(cfg)
        runtime_.config = cfg
        runtime_.reload_gateway()
        return {"ok": True}

    @app.post("/api/providers/custom/{provider_id}/test")
    async def api_provider_custom_test(provider_id: str) -> dict[str, Any]:
        record = provider_registry.get_provider(provider_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Proveedor no encontrado")
        gateway = ModelGateway(providers_from_config(cfg), bus=None, path=None)
        response = await asyncio.to_thread(
            gateway.chat,
            [{"role": "user", "content": "Responde solo: operativo."}],
            task="chat",
            max_tokens=32,
            provider_id=provider_id,
        )
        return {
            "ok": response.ok,
            "provider": provider_id,
            "model": response.model,
            "text": truncate(response.text, 300),
            "error": truncate(response.error, 500),
            "latency_ms": response.latency_ms,
        }

    @app.post("/api/providers/custom/{provider_id}/use")
    async def api_provider_custom_use(provider_id: str) -> dict[str, Any]:
        runtime_ = runtime()
        if provider_registry.get_provider(provider_id) is None:
            raise HTTPException(status_code=404, detail="Proveedor no encontrado")
        provider_registry.set_enabled(provider_id, True)
        cfg.intelligence.provider = provider_id
        save_config(cfg)
        runtime_.config = cfg
        runtime_.reload_gateway()
        if runtime_.voice is not None and getattr(runtime_.voice, "brain", None) is not None:
            runtime_.voice.brain.config = cfg
        return {"ok": True, "current": provider_id}

    @app.post("/api/providers/{provider}/key")
    async def api_provider_key(provider: str, body: ProviderKeyRequest) -> dict[str, Any]:
        runtime_ = runtime()
        try:
            settings = _provider_settings(cfg, provider)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        secretstore.set_secret(f"{provider}_api_key", body.api_key)
        settings.enabled = True
        if body.model.strip():
            settings.model = body.model.strip()
        if body.base_url.strip():
            settings.base_url = body.base_url.strip().rstrip("/")
        save_config(cfg)
        runtime_.config = cfg
        runtime_.reload_gateway()
        runtime_.bus.publish(
            Event(type="provider.key", summary=f"API key guardada para {provider}", data={"provider": provider})
        )
        return {"ok": True, "provider": _provider_info(cfg, provider)}

    @app.delete("/api/providers/{provider}/key")
    async def api_provider_key_delete(provider: str) -> dict[str, Any]:
        runtime_ = runtime()
        try:
            settings = _provider_settings(cfg, provider)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        secretstore.delete(f"{provider}_api_key")
        settings.enabled = False
        if cfg.intelligence.provider == provider:
            cfg.intelligence.provider = "lmstudio"
        save_config(cfg)
        runtime_.config = cfg
        runtime_.reload_gateway()
        return {"ok": True, "provider": _provider_info(cfg, provider)}

    @app.post("/api/providers/{provider}/test")
    async def api_provider_test(provider: str) -> dict[str, Any]:
        try:
            _provider_settings(cfg, provider)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        gateway = ModelGateway(providers_from_config(cfg), bus=None, path=None)
        response = await asyncio.to_thread(
            gateway.chat,
            [{"role": "user", "content": "Responde solo: operativo."}],
            task="chat",
            max_tokens=32,
            provider_id=provider,
        )
        return {
            "ok": response.ok,
            "provider": provider,
            "model": response.model,
            "text": truncate(response.text, 300),
            "error": truncate(response.error, 500),
            "latency_ms": response.latency_ms,
        }

    @app.post("/api/providers/{provider}/use")
    async def api_provider_use(provider: str, body: ProviderUseRequest) -> dict[str, Any]:
        runtime_ = runtime()
        try:
            settings = _provider_settings(cfg, provider)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if not secretstore.has(f"{provider}_api_key") and not os.environ.get(
            settings.api_key_env, ""
        ):
            raise HTTPException(status_code=400, detail="Falta la API key de este proveedor")
        settings.enabled = True
        if body.model.strip():
            settings.model = body.model.strip()
        cfg.intelligence.provider = provider
        save_config(cfg)
        runtime_.config = cfg
        runtime_.reload_gateway()
        if runtime_.voice is not None and getattr(runtime_.voice, "brain", None) is not None:
            runtime_.voice.brain.config = cfg
        return {"ok": True, "provider": _provider_info(cfg, provider)}

    @app.get("/api/models/residency")
    async def api_model_residency() -> dict[str, Any]:
        return runtime().residency.status()

    @app.post("/api/models/residency/ensure")
    async def api_model_residency_ensure(body: ModelEnsureRequest) -> dict[str, Any]:
        return await asyncio.to_thread(
            runtime().residency.ensure, body.model, kind=body.kind
        )

    @app.post("/api/models/residency/release")
    async def api_model_residency_release() -> dict[str, Any]:
        return await asyncio.to_thread(runtime().residency.release)

    @app.get("/api/models/gateway")
    async def api_model_gateway() -> dict[str, Any]:
        return runtime().gateway.health()

    @app.get("/api/models/gateway/recent")
    async def api_model_gateway_recent(limit: int = 30) -> dict[str, Any]:
        return {"calls": runtime().gateway.recent(limit=limit)}

    @app.get("/api/models")
    async def api_models() -> dict[str, Any]:
        runtime_ = runtime()
        current = (
            LOCAL_CHAT_MODEL
            if cfg.intelligence.provider == "lmstudio"
            else cfg.intelligence.gemini.model
            if cfg.intelligence.provider == "gemini"
            else cfg.intelligence.openrouter.model
            if cfg.intelligence.provider == "openrouter"
            else (provider_registry.get_provider(cfg.intelligence.provider).model
                  if cfg.intelligence.provider.startswith("api_")
                  and provider_registry.get_provider(cfg.intelligence.provider)
                  else cfg.intelligence.opencode.model)
        )
        return {
            "vlm": runtime_.vlm.status(),
            "brain": runtime_.voice.brain.status() if runtime_.voice else None,
            "intelligence": runtime_.config.intelligence.model_dump(mode="json"),
            "chat": {
                "current": current,
                "default": DEFAULT_CHAT_MODEL,
                "vision_model": cfg.intelligence.cloud_vision.model,
                "options": CHAT_MODELS,
            },
        }

    @app.post("/api/models/chat")
    async def api_select_chat_model(body: ModelSelectRequest) -> dict[str, Any]:
        runtime_ = runtime()
        option = get_chat_model(body.model.strip())
        if option is None:
            raise HTTPException(status_code=400, detail="Modelo no reconocido")
        if not option.get("verified"):
            raise HTTPException(
                status_code=409,
                detail=f"El modelo no superó la prueba en este equipo: {option.get('note', '')}",
            )
        if runtime_.voice is not None:
            voice_state = runtime_.voice.status().get("state", "idle")
            if voice_state not in {"idle", "follow_up"}:
                raise HTTPException(
                    status_code=409,
                    detail="Espere a que JARVIS termine de hablar o procesar antes de cambiar de modelo",
                )
        option_provider = option.get("provider", "opencode")
        previous_provider = cfg.intelligence.provider
        previous_opencode_model = cfg.intelligence.opencode.model
        previous_lmstudio_model = cfg.intelligence.lmstudio.model
        previous_model = (
            LOCAL_CHAT_MODEL if previous_provider == "lmstudio" else previous_opencode_model
        )
        if previous_model == option["id"]:
            return {
                "ok": True,
                "changed": False,
                "model": option["id"],
                "latency_ms": 0,
                "message": "El modelo ya estaba activo",
            }
        if option_provider == "lmstudio":
            cfg.intelligence.provider = "lmstudio"
            cfg.intelligence.lmstudio.enabled = True
            cfg.intelligence.lmstudio.model = str(
                option.get("model") or cfg.intelligence.lmstudio.model
            )
            save_config(cfg)
            loaded, load_error = await asyncio.to_thread(
                runtime_.vlm.local.ensure_loaded, cfg.intelligence.lmstudio.model
            )
            if not loaded:
                cfg.intelligence.provider = previous_provider
                cfg.intelligence.opencode.model = previous_opencode_model
                cfg.intelligence.lmstudio.model = previous_lmstudio_model
                save_config(cfg)
                return JSONResponse(
                    status_code=502,
                    content={
                        "ok": False,
                        "model": option["id"],
                        "previous": previous_model,
                        "error": load_error or "No se pudo cargar el modelo local",
                    },
                )
        else:
            cfg.intelligence.provider = "opencode"
            cfg.intelligence.opencode.model = option["id"]
            # FASE 2: no forzar una sesión nueva al cambiar de modelo. El
            # transporte (CLI/HTTP) decide si reutiliza una sesión existente.
            cfg.intelligence.opencode.timeout_seconds = min(
                cfg.intelligence.opencode.timeout_seconds, 60
            )
            save_config(cfg)
        started = time.perf_counter()
        ok, text, error = await asyncio.to_thread(_probe_chat_model, cfg)
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        if not ok:
            cfg.intelligence.provider = previous_provider
            cfg.intelligence.opencode.model = previous_opencode_model
            cfg.intelligence.lmstudio.model = previous_lmstudio_model
            save_config(cfg)
            if option_provider == "lmstudio":
                await asyncio.to_thread(runtime_.vlm.unload_local)
            return JSONResponse(
                status_code=502,
                content={
                    "ok": False,
                    "model": option["id"],
                    "previous": previous_model,
                    "latency_ms": elapsed_ms,
                    "error": error or "El modelo no respondió",
                },
            )
        if option_provider == "lmstudio":
            runtime_.vlm.mark_local_loaded()
        else:
            try:
                await asyncio.to_thread(runtime_.vlm.unload_local)
            except Exception:
                pass
        if runtime_.voice is not None:
            runtime_.voice.brain.config = cfg
        runtime_.bus.publish(
            Event(
                type="system.model",
                summary=f"Modelo de chat cambiado a {option['label']}",
                data={"model": option["id"], "latency_ms": elapsed_ms},
            )
        )
        return {
            "ok": True,
            "changed": True,
            "model": option["id"],
            "previous": previous_model,
            "latency_ms": elapsed_ms,
            "sample": truncate(text, 220),
        }

    # ------------------------------------------------------------------ autonomy
    @app.get("/api/autonomy")
    async def api_autonomy() -> dict[str, Any]:
        runtime_ = runtime()
        return {
            "missions": runtime_.mission_engine.stats(),
            "agents": runtime_.agent_store.stats(),
            "memory": runtime_.semantic.stats(),
            "tools": runtime_.tools.stats(),
            "approvals": runtime_.approvals.stats(),
            "models": runtime_.gateway.stats(),
            "routines": len(runtime_.agent_store.list_routines()),
        }

    @app.get("/api/missions")
    async def api_missions(status: str = "", limit: int = 50) -> dict[str, Any]:
        return {
            "missions": runtime().mission_engine.list(status=status or None, limit=limit),
            "stats": runtime().mission_engine.stats(),
        }

    @app.post("/api/missions")
    async def api_mission_create(body: MissionCreateRequest) -> dict[str, Any]:
        runtime_ = runtime()
        mission = runtime_.mission_engine.create(
            body.goal,
            title=body.title,
            priority=body.priority,
            acceptance=body.acceptance,
            plan=body.plan,
            budget=body.budget,
        )
        if body.start:
            runtime_.mission_engine.approve(mission.id)
            runtime_.mission_engine.start(mission.id)
        return runtime_.mission_engine.status(mission.id)

    @app.get("/api/missions/{mission_id}")
    async def api_mission_get(mission_id: str) -> dict[str, Any]:
        try:
            return runtime().mission_engine.status(mission_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/missions/{mission_id}/approve")
    async def api_mission_approve(mission_id: str) -> dict[str, Any]:
        try:
            runtime().mission_engine.approve(mission_id)
            return runtime().mission_engine.status(mission_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/missions/{mission_id}/start")
    async def api_mission_start(mission_id: str) -> dict[str, Any]:
        try:
            runtime().mission_engine.start(mission_id)
            return runtime().mission_engine.status(mission_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/missions/{mission_id}/run")
    async def api_mission_run(mission_id: str, body: MissionRunRequest) -> dict[str, Any]:
        runtime_ = runtime()
        try:
            mission = runtime_.mission_engine.start(mission_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if mission.status.value in {"queued", "approved"}:
            threading.Thread(
                target=runtime_.mission_engine.run_mission,
                args=(mission_id,),
                kwargs={"max_steps": body.max_steps},
                name=f"jarvis-mission-{mission_id}",
                daemon=True,
            ).start()
        return runtime_.mission_engine.status(mission_id)

    @app.post("/api/missions/{mission_id}/pause")
    async def api_mission_pause(mission_id: str) -> dict[str, Any]:
        try:
            runtime().mission_engine.pause(mission_id)
            return runtime().mission_engine.status(mission_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/missions/{mission_id}/resume")
    async def api_mission_resume(mission_id: str) -> dict[str, Any]:
        try:
            runtime().mission_engine.resume(mission_id)
            return runtime().mission_engine.status(mission_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/missions/{mission_id}/cancel")
    async def api_mission_cancel(mission_id: str) -> dict[str, Any]:
        try:
            runtime().mission_engine.cancel(mission_id)
            return runtime().mission_engine.status(mission_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/missions/{mission_id}/next")
    async def api_mission_next(mission_id: str) -> dict[str, Any]:
        try:
            return runtime().mission_engine.next_action(mission_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/agents")
    async def api_agents() -> dict[str, Any]:
        runtime_ = runtime()
        return {
            "agents": [agent.to_dict() for agent in runtime_.agent_store.list_agents()],
            "stats": runtime_.agent_store.stats(),
        }

    @app.post("/api/agents")
    async def api_agent_create(body: AgentCreateRequest) -> dict[str, Any]:
        runtime_ = runtime()
        agent = runtime_.agent_store.upsert_agent(
            name=body.name,
            role=body.role,
            instructions=body.instructions,
            tools=body.tools,
            budget=body.budget,
            memory_scope=body.memory_scope,
        )
        return agent.to_dict()

    @app.get("/api/cu")
    async def api_cu_list(limit: int = 20) -> dict[str, Any]:
        return {"runs": runtime().cu.list(limit=limit)}

    @app.post("/api/cu/run")
    async def api_cu_run(body: ComputerUseRequest) -> dict[str, Any]:
        runtime_ = runtime()
        try:
            return await asyncio.to_thread(runtime_.cu.run, body.goal)
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/cu/{run_id}")
    async def api_cu_get(run_id: str) -> dict[str, Any]:
        run = runtime().cu.get(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Ejecución no encontrada")
        return run

    @app.get("/api/teams")
    async def api_teams(limit: int = 20) -> dict[str, Any]:
        return {"teams": runtime().team.list(limit=limit)}

    @app.post("/api/teams/run")
    async def api_team_run(body: TeamRunRequest) -> dict[str, Any]:
        runtime_ = runtime()
        try:
            return await asyncio.to_thread(
                runtime_.team.run,
                body.goal,
                members=body.members or None,
            )
        except (KeyError, ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/teams/{team_id}")
    async def api_team_get(team_id: str) -> dict[str, Any]:
        team = runtime().team.get(team_id)
        if team is None:
            raise HTTPException(status_code=404, detail="Equipo no encontrado")
        return team

    @app.get("/api/agents/{agent_id}/runs")
    async def api_agent_runs(agent_id: str, limit: int = 20) -> dict[str, Any]:
        runtime_ = runtime()
        if runtime_.agent_store.get_agent(agent_id) is None:
            raise HTTPException(status_code=404, detail="Agente no encontrado")
        return {"runs": runtime_.agent_store.list_runs(agent_id, limit=limit)}

    @app.post("/api/agents/{agent_id}/run")
    async def api_agent_run(agent_id: str, body: AgentRunRequest) -> dict[str, Any]:
        runtime_ = runtime()
        try:
            return await asyncio.to_thread(
                runtime_.agent_runtime.run,
                agent_id,
                body.prompt,
                max_steps=body.max_steps,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/memory/facts")
    async def api_memory_facts(scope: str = "user", limit: int = 50) -> dict[str, Any]:
        runtime_ = runtime()
        return {
            "facts": runtime_.semantic.profile(scope=scope, limit=limit),
            "stats": runtime_.semantic.stats(),
        }

    @app.post("/api/memory/facts")
    async def api_memory_remember(body: MemoryRememberRequest) -> dict[str, Any]:
        return runtime().semantic.remember(
            scope=body.scope,
            key=body.key,
            value=body.value,
            importance=body.importance,
            source="api",
        )

    @app.delete("/api/memory/facts/{fact_id}")
    async def api_memory_forget(fact_id: str) -> dict[str, Any]:
        return {"ok": runtime().semantic.forget(fact_id)}

    @app.post("/api/memory/search")
    async def api_memory_search(body: MemorySearchRequest) -> dict[str, Any]:
        return {
            "results": runtime().semantic.search(
                body.query, scope=body.scope, limit=body.limit
            )
        }

    @app.post("/api/memory/consolidate")
    async def api_memory_consolidate(scope: str = "") -> dict[str, Any]:
        return runtime().semantic.consolidate(scope or None)

    @app.get("/api/memory/embeddings")
    async def api_memory_embeddings() -> dict[str, Any]:
        embed = runtime().semantic.embed
        if embed is None:
            return {
                "ok": False,
                "error": "Sin modelo de embeddings configurado; memoria léxica",
                "model": "",
            }
        return await asyncio.to_thread(embed.probe)

    @app.get("/api/approvals")
    async def api_approvals() -> dict[str, Any]:
        runtime_ = runtime()
        return {
            "pending": runtime_.approvals.pending(),
            "recent": runtime_.approvals.recent(20),
            "stats": runtime_.approvals.stats(),
        }

    @app.post("/api/approvals/{approval_id}/approve")
    async def api_approval_approve(approval_id: str, body: ApprovalDecisionRequest | None = None) -> dict[str, Any]:
        record = runtime().approvals.decide(approval_id, True, by="dashboard")
        if record is None:
            raise HTTPException(status_code=404, detail="Aprobación no encontrada")
        return record

    @app.post("/api/approvals/{approval_id}/deny")
    async def api_approval_deny(approval_id: str, body: ApprovalDecisionRequest | None = None) -> dict[str, Any]:
        record = runtime().approvals.decide(approval_id, False, by="dashboard")
        if record is None:
            raise HTTPException(status_code=404, detail="Aprobación no encontrada")
        return record

    @app.get("/api/tools")
    async def api_tools() -> dict[str, Any]:
        runtime_ = runtime()
        return {
            "tools": runtime_.tools.list(),
            "recent": runtime_.tools.recent_runs(20),
            "stats": runtime_.tools.stats(),
        }

    @app.post("/api/research")
    async def api_research(body: ResearchRequest) -> dict[str, Any]:
        runtime_ = runtime()
        return await asyncio.to_thread(runtime_.research.run, body.question)

    @app.get("/api/research")
    async def api_research_list(limit: int = 20) -> dict[str, Any]:
        return {"reports": runtime().research.list(limit=limit)}

    @app.get("/api/research/{report_id}")
    async def api_research_get(report_id: str) -> dict[str, Any]:
        report = runtime().research.get(report_id)
        if report is None:
            raise HTTPException(status_code=404, detail="Informe no encontrado")
        return report

    @app.get("/api/routines")
    async def api_routines() -> dict[str, Any]:
        return {"routines": runtime().agent_scheduler.list()}

    @app.post("/api/routines")
    async def api_routine_create(body: RoutineCreateRequest) -> dict[str, Any]:
        runtime_ = runtime()
        if runtime_.agent_store.get_agent(body.agent_id) is None:
            raise HTTPException(status_code=404, detail="Agente no encontrado")
        routine = runtime_.agent_scheduler.add(
            body.agent_id,
            body.name,
            body.prompt,
            every_seconds=body.every_seconds,
            at_time=body.at_time,
        )
        return routine.to_dict()

    @app.post("/api/routines/{routine_id}/run")
    async def api_routine_run(routine_id: str) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(runtime().agent_scheduler.run_now, routine_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.delete("/api/routines/{routine_id}")
    async def api_routine_delete(routine_id: str) -> dict[str, Any]:
        return {"ok": runtime().agent_scheduler.delete(routine_id)}

    @app.get("/api/mouse/status")
    async def api_mouse_status() -> dict[str, Any]:
        return runtime().mouse.status()

    @app.post("/api/mouse/enable")
    async def api_mouse_enable(body: MouseEnableRequest) -> dict[str, Any]:
        runtime_ = runtime()
        if body.enabled and not body.confirm:
            raise HTTPException(
                status_code=400,
                detail="Activar el control de ratón requiere confirm=true",
            )
        cfg.automation.allow_mouse_movement = body.enabled
        save_config(cfg)
        runtime_.config = cfg
        return {"ok": True, "mouse": runtime_.mouse.set_enabled(body.enabled)}

    @app.post("/api/mouse/move")
    async def api_mouse_move(body: MouseMoveRequest) -> dict[str, Any]:
        runtime_ = runtime()
        try:
            return await asyncio.to_thread(
                runtime_.mouse.move_to,
                body.x,
                body.y,
                body.duration,
            )
        except MouseDisabled as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/mouse/stop")
    async def api_mouse_stop() -> dict[str, Any]:
        return runtime().mouse.stop()

    @app.get("/api/actions")
    async def api_actions() -> dict[str, Any]:
        automation = runtime().automation
        return {"pending": automation.pending() if automation else [], "status": automation.status() if automation else None}

    @app.post("/api/actions/request")
    async def api_action_request(body: ActionRequestModel) -> dict[str, Any]:
        automation = runtime().automation
        if automation is None:
            raise HTTPException(status_code=503, detail="Automatización no disponible")
        return await asyncio.to_thread(
            automation.request,
            body.action,
            body.params,
            requested_by=body.requested_by,
            wait=body.wait,
        )

    @app.post("/api/actions/{action_id}/approve")
    async def api_action_approve(action_id: str) -> dict[str, Any]:
        automation = runtime().automation
        if automation is None:
            raise HTTPException(status_code=503, detail="Automatización no disponible")
        result = automation.decide(action_id, True)
        if not result.get("ok"):
            return result
        return await asyncio.to_thread(automation.execute, action_id)

    @app.post("/api/actions/{action_id}/deny")
    async def api_action_deny(action_id: str) -> dict[str, Any]:
        automation = runtime().automation
        if automation is None:
            raise HTTPException(status_code=503, detail="Automatización no disponible")
        return automation.decide(action_id, False)

    @app.get("/api/vision")
    async def api_vision() -> dict[str, Any]:
        return runtime().vision_status()

    @app.patch("/api/vision")
    async def api_vision_patch(body: VisionPatch) -> dict[str, Any]:
        runtime_ = runtime()
        changed: dict[str, Any] = {}
        if body.provider is not None:
            if body.provider == "local":
                load = await asyncio.to_thread(runtime_.vlm.load_local)
                if not load.get("ok"):
                    return JSONResponse(
                        {
                            "ok": False,
                            "error": load.get("error", "No se pudo cargar el modelo local"),
                            "load": load,
                        },
                        status_code=503,
                    )
                changed["load_local"] = load
            cfg.vision.vlm_provider = body.provider
            changed["provider"] = body.provider
        if body.load_local:
            load = await asyncio.to_thread(runtime_.vlm.load_local)
            if not load.get("ok"):
                return JSONResponse(
                    {
                        "ok": False,
                        "error": load.get("error", "No se pudo cargar el modelo local"),
                        "load": load,
                    },
                    status_code=503,
                )
            changed["load_local"] = load
        if body.unload_local:
            changed["unload_local"] = await asyncio.to_thread(runtime_.vlm.unload_local)
        if body.cloud_images is not None:
            if body.cloud_images and not body.confirm:
                raise HTTPException(status_code=400, detail="Activar imágenes en la nube requiere confirm=true")
            if body.cloud_images and not cfg.intelligence.cloud_vision.enabled:
                raise HTTPException(status_code=400, detail="cloud_vision no está configurado")
            cfg.privacy.cloud_images = body.cloud_images
            changed["cloud_images"] = body.cloud_images
        if changed:
            save_config(cfg)
            runtime_.bus.publish(
                Event(type="vision.updated", summary="Configuración de visión actualizada", data=changed)
            )
        return {"ok": True, "changed": changed, "vision": runtime_.vision_status()}

    @app.post("/api/vision/local/load")
    async def api_vision_local_load() -> dict[str, Any]:
        runtime_ = runtime()
        result = await asyncio.to_thread(runtime_.vlm.load_local)
        if not result.get("ok"):
            return JSONResponse(
                {"ok": False, "error": result.get("error", "No se pudo cargar el modelo local"), "load": result},
                status_code=503,
            )
        return {"ok": True, "load": result, "vision": runtime_.vision_status()}

    @app.post("/api/vision/local/unload")
    async def api_vision_local_unload() -> dict[str, Any]:
        runtime_ = runtime()
        result = await asyncio.to_thread(runtime_.vlm.unload_local)
        if result.get("ok"):
            # An explicit unload means the user wants local vision disabled,
            # not silently reloaded by the previous `local`/`auto` preference.
            cfg.vision.vlm_provider = "opencode"
            save_config(cfg)
            runtime_.bus.publish(
                Event(
                    type="vision.updated",
                    summary="VLM local desactivado y descargado",
                    data={"provider": "opencode", "unloaded": True},
                )
            )
        return {"ok": bool(result.get("ok")), "unload": result, "vision": runtime_.vision_status()}

    @app.post("/api/vision/local/remove")
    async def api_vision_local_remove() -> dict[str, Any]:
        runtime_ = runtime()
        local_model = runtime_.vlm.local.settings.model
        if (
            cfg.intelligence.provider in {"lmstudio", "auto"}
            and cfg.intelligence.lmstudio.enabled
            and runtime_.vlm.local._model_key(cfg.intelligence.lmstudio.model)
            == runtime_.vlm.local._model_key(local_model)
        ):
            raise HTTPException(
                status_code=409,
                detail="Este VLM también está seleccionado para chat local. Cambie primero el modelo de chat.",
            )
        result = await asyncio.to_thread(runtime_.vlm.remove_local)
        if not result.get("ok"):
            return JSONResponse(
                {"ok": False, "error": result.get("error", "No se pudo quitar el VLM local"), "remove": result},
                status_code=409,
            )
        cfg.vision.vlm_provider = "opencode"
        cfg.intelligence.lmstudio.enabled = False
        runtime_.gateway.providers = [
            provider for provider in runtime_.gateway.providers if provider.id != "lmstudio"
        ]
        save_config(cfg)
        runtime_.bus.publish(
            Event(
                type="vision.updated",
                summary="VLM local eliminado del equipo",
                data={"provider": "opencode", "removed": True, "model": result.get("model")},
            )
        )
        return {"ok": True, "remove": result, "vision": runtime_.vision_status()}

    @app.get("/api/privacy")
    async def api_privacy() -> dict[str, Any]:
        return runtime().privacy_status()

    @app.patch("/api/privacy")
    async def api_privacy_patch(body: PrivacyPatch) -> dict[str, Any]:
        runtime_ = runtime()
        changed: dict[str, Any] = {}
        if body.cloud_images is not None:
            if body.cloud_images and not body.confirm:
                raise HTTPException(status_code=400, detail="Activar imágenes en la nube requiere confirm=true")
            if body.cloud_images and not cfg.intelligence.cloud_vision.enabled:
                raise HTTPException(status_code=400, detail="cloud_vision no está configurado")
            cfg.privacy.cloud_images = body.cloud_images
            changed["cloud_images"] = body.cloud_images
        if body.allow_desktop_actions is not None:
            if body.allow_desktop_actions and not body.confirm:
                raise HTTPException(status_code=400, detail="Activar acciones requiere confirm=true")
            cfg.privacy.allow_desktop_actions = body.allow_desktop_actions
            changed["allow_desktop_actions"] = body.allow_desktop_actions
        if body.retention_days is not None:
            cfg.privacy.retention_days = body.retention_days
            changed["retention_days"] = body.retention_days
        if body.exact_keyword_fallback is not None:
            cfg.voice.exact_keyword_fallback = body.exact_keyword_fallback
            changed["exact_keyword_fallback"] = body.exact_keyword_fallback
        save_config(cfg)
        runtime_.bus.publish(
            Event(type="privacy.updated", summary="Configuración de privacidad actualizada", data=changed)
        )
        return {"ok": True, "changed": changed, "privacy": runtime_.privacy_status()}

    @app.get("/api/config")
    async def api_config() -> dict[str, Any]:
        return cfg.model_dump(mode="json", by_alias=True)

    @app.post("/api/system/stop")
    async def api_stop() -> dict[str, Any]:
        runtime_ = runtime()
        app.state.stop_requested = True

        def shutdown() -> None:
            time.sleep(0.3)
            try:
                runtime_.shutdown()
            finally:
                if os.environ.get("JARVIS_NO_EXIT") != "1":
                    os._exit(0)

        threading.Thread(target=shutdown, name="jarvis-shutdown", daemon=True).start()
        return {"ok": True, "message": "JARVIS se está deteniendo"}

    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        provided = websocket.query_params.get("token", "")
        if not secrets.compare_digest(provided, app.state.token):
            await websocket.close(code=4401)
            return
        await websocket.accept()
        runtime_ = runtime()
        try:
            await websocket.send_json({
                "type": "snapshot",
                "status": runtime_.status(),
                "state": await runtime_.screen_state(include_events=30),
                "pending_actions": runtime_.automation.pending() if runtime_.automation else [],
            })
            iterator = runtime_.bus.subscribe().__aiter__()
            event_task: asyncio.Task[Any] = asyncio.create_task(iterator.__anext__())
            try:
                while True:
                    done, _pending = await asyncio.wait(
                        {event_task}, timeout=max(0.5, cfg.dashboard.refresh_ms / 1000)
                    )
                    if event_task in done:
                        try:
                            event = event_task.result()
                        except StopAsyncIteration:
                            break
                        await websocket.send_json({"type": "event", "event": event})
                        event_task = asyncio.create_task(iterator.__anext__())
                    await websocket.send_json({
                        "type": "status",
                        "status": runtime_.status(),
                        "pending_actions": runtime_.automation.pending() if runtime_.automation else [],
                    })
            finally:
                if not event_task.done():
                    event_task.cancel()
                try:
                    await iterator.aclose()
                except Exception:
                    pass
        except WebSocketDisconnect:
            pass
        except Exception as exc:
            log.debug("websocket cerrado: %s", exc)
            try:
                await websocket.close()
            except Exception:
                pass

    return app
