from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from .service import BrainService

router = APIRouter(prefix="/api/brain", tags=["brain"])


class IngestRequest(BaseModel):
    text: str | None = Field(default=None, max_length=200_000)
    path: str | None = Field(default=None, max_length=1000)
    title: str = Field(default="", max_length=200)
    kind: str = Field(default="semantic", max_length=40)
    source_type: str = Field(default="api", max_length=40)
    project: str = Field(default="", max_length=120)
    metadata: dict[str, Any] = Field(default_factory=dict)
    wait: bool = False


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    limit: int = Field(default=8, ge=1, le=50)
    kind: str = Field(default="", max_length=40)
    project: str = Field(default="", max_length=120)
    min_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    include_history: bool = False


class FeedbackRequest(BaseModel):
    node_id: str = Field(min_length=3, max_length=120)
    rating: int = Field(ge=-1, le=1)
    comment: str = Field(default="", max_length=2000)


def _brain(request: Request) -> BrainService:
    runtime = getattr(request.app.state, "runtime", None)
    brain = getattr(runtime, "brain", None) if runtime is not None else None
    if brain is None:
        raise HTTPException(status_code=503, detail="JARVIS BRAIN no está inicializado")
    if not brain.settings.enabled:
        raise HTTPException(status_code=503, detail="JARVIS BRAIN está desactivado")
    return brain


@router.get("/status")
async def brain_status(request: Request) -> dict[str, Any]:
    return await asyncio.to_thread(_brain(request).status)


@router.get("/metrics")
async def brain_metrics(request: Request) -> dict[str, Any]:
    return await asyncio.to_thread(_brain(request).metrics)


@router.post("/ingest")
async def brain_ingest(body: IngestRequest, request: Request) -> dict[str, Any]:
    brain = _brain(request)
    if body.text:
        return await asyncio.to_thread(
            brain.ingest_text,
            body.text,
            title=body.title,
            kind=body.kind,
            source_type=body.source_type,
            project=body.project,
            metadata=body.metadata,
            wait=body.wait,
        )
    if body.path:
        try:
            result = await asyncio.to_thread(
                brain.ingest_file,
                body.path,
                project=body.project,
                wait=body.wait,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"No se pudo ingerir: {exc}") from exc
        if not result.get("ok"):
            raise HTTPException(status_code=403, detail=result.get("error", "fuente no autorizada"))
        return result
    raise HTTPException(status_code=400, detail="Envía text o path")


@router.post("/search")
async def brain_search(body: SearchRequest, request: Request) -> dict[str, Any]:
    brain = _brain(request)
    hits = await asyncio.to_thread(
        brain.search,
        body.query,
        limit=body.limit,
        kind=body.kind,
        project=body.project,
        min_confidence=body.min_confidence,
        include_history=body.include_history,
    )
    return {"ok": True, "query": body.query, "hits": hits, "count": len(hits)}


@router.get("/graph")
async def brain_graph(
    request: Request,
    limit: int = Query(default=220, ge=1, le=500),
    kind: str = Query(default="", max_length=40),
    project: str = Query(default="", max_length=120),
    min_confidence: float = Query(default=0.0, ge=0.0, le=1.0),
    since: float = Query(default=0.0, ge=0.0),
    search: str = Query(default="", max_length=500),
) -> dict[str, Any]:
    brain = _brain(request)
    return await asyncio.to_thread(
        brain.graph,
        limit=limit,
        kind=kind,
        project=project,
        min_confidence=min_confidence,
        since=since,
        search=search,
    )


@router.get("/node/{node_id}")
async def brain_node(
    node_id: str,
    request: Request,
    include_history: bool = Query(default=True),
) -> dict[str, Any]:
    brain = _brain(request)
    node = await asyncio.to_thread(brain.node, node_id, include_history)
    if node is None:
        raise HTTPException(status_code=404, detail="Nodo no encontrado")
    return {"ok": True, "node": node}


@router.get("/timeline")
async def brain_timeline(
    request: Request,
    limit: int = Query(default=80, ge=1, le=300),
    project: str = Query(default="", max_length=120),
) -> dict[str, Any]:
    brain = _brain(request)
    items = await asyncio.to_thread(brain.timeline, limit, project)
    return {"ok": True, "items": items, "count": len(items)}


@router.get("/projects")
async def brain_projects(request: Request) -> dict[str, Any]:
    brain = _brain(request)
    items = await asyncio.to_thread(brain.projects)
    return {"ok": True, "projects": items, "count": len(items)}


@router.get("/sources")
async def brain_sources(
    request: Request,
    limit: int = Query(default=200, ge=1, le=1000),
) -> dict[str, Any]:
    brain = _brain(request)
    return {"ok": True, "sources": await asyncio.to_thread(brain.sources, limit)}


@router.get("/events")
async def brain_events(
    request: Request,
    limit: int = Query(default=40, ge=1, le=500),
) -> dict[str, Any]:
    brain = _brain(request)
    return {"ok": True, "events": await asyncio.to_thread(brain.events, limit)}


@router.post("/scan")
async def brain_scan(request: Request, wait: bool = Query(default=False)) -> dict[str, Any]:
    brain = _brain(request)
    return await asyncio.to_thread(brain.scan_sources, wait=wait)


@router.post("/feedback")
async def brain_feedback(body: FeedbackRequest, request: Request) -> dict[str, Any]:
    brain = _brain(request)
    try:
        result = await asyncio.to_thread(brain.feedback, body.node_id, body.rating, body.comment)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True, "feedback": result}


@router.post("/backup")
async def brain_backup(request: Request) -> dict[str, Any]:
    brain = _brain(request)
    return await asyncio.to_thread(brain.backup)


@router.get("/export")
async def brain_export(
    request: Request,
    limit: int = Query(default=5000, ge=1, le=20000),
) -> dict[str, Any]:
    brain = _brain(request)
    return await asyncio.to_thread(brain.export, limit)
