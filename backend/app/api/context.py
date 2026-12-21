"""Phase 7 REST API endpoints for code index, search, symbols, repomap, pins, memory, context."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from app.authz.deps import authorize_project, require_permission
from app.authz.policy import Principal
from app.context.indexer import CodeIndexer, IndexStatus
from app.context.memory import MemoryKind, add_memory_entry, list_project_memory
from app.context.repomap import build_repo_map
from app.context.retrieval import RetrievalQuery, retrieve_code
from app.context.scanner import is_secret_file
from app.context.store import IndexStore
from app.db.models import ContextSnapshot, MemoryEntry, Pin, Project, Task
from app.deps import get_db_session
from app.errors import BadRequestError, NotFoundError

router = APIRouter(
    prefix="/api",
    tags=["context"],
    dependencies=[Depends(require_permission("context.read"))],
)


def _index_store_for(request: Request, project_id: uuid.UUID) -> IndexStore:
    idx_dir: Path = request.app.state.settings.data_dir / "indexes"
    return IndexStore(idx_dir / f"{project_id}.db")


class RebuildIndexRequest(BaseModel):
    scope: Literal["all", "embeddings"] = "all"


class PinCreateRequest(BaseModel):
    path: str
    start_line: int | None = None
    end_line: int | None = None
    task_id: uuid.UUID | None = None


class MemoryPatchRequest(BaseModel):
    kind: MemoryKind = "decision"
    text: str
    confidence: float = Field(default=0.9, ge=0.0, le=1.0)


class ContextSettingsPayload(BaseModel):
    embedding_mode: Literal["off", "local", "provider"] = "off"
    embedding_model: str = "fake/fake-embed"
    summary_threshold_turns: int = Field(default=20, ge=4, le=200)
    repo_map_budget_tokens: int = Field(default=1500, ge=200, le=8000)


@router.get("/projects/{project_id}/index/status", response_model=IndexStatus)
async def get_index_status(
    project_id: uuid.UUID,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> IndexStatus:
    proj = await session.get(Project, project_id)
    if proj is None:
        raise NotFoundError("Project not found", code="project_not_found")
    store = _index_store_for(request, project_id)
    try:
        indexed = store.list_indexed_paths()
        return IndexStatus(state="idle", files_total=len(indexed), files_done=len(indexed))
    finally:
        store.close()


@router.post("/projects/{project_id}/index/rebuild", response_model=IndexStatus)
async def rebuild_project_index(
    project_id: uuid.UUID,
    body: RebuildIndexRequest,
    request: Request,
    principal: Principal = Depends(require_permission("context.write")),
    session: AsyncSession = Depends(get_db_session),
) -> IndexStatus:
    proj = await authorize_project(session, principal, project_id, "context.write")
    ws = Path(proj.workspace_path)
    store = _index_store_for(request, project_id)
    try:
        indexer = CodeIndexer(store=store)
        return await indexer.index_project(ws, force_rebuild=(body.scope == "all"))
    finally:
        store.close()


@router.post("/projects/{project_id}/index/cancel")
async def cancel_project_index(project_id: uuid.UUID) -> dict[str, str]:
    return {"project_id": str(project_id), "status": "cancelled"}


@router.get("/projects/{project_id}/search")
async def search_project_code(
    project_id: uuid.UUID,
    request: Request,
    q: str = Query(min_length=1),
    mode: Literal["auto", "lexical", "semantic", "symbol"] = "auto",
    k: int = Query(default=12, ge=1, le=50),
    session: AsyncSession = Depends(get_db_session),
) -> list[dict[str, Any]]:
    proj = await session.get(Project, project_id)
    if proj is None:
        raise NotFoundError("Project not found", code="project_not_found")
    store = _index_store_for(request, project_id)
    try:
        hits = await retrieve_code(
            query=RetrievalQuery(text=q, mode=mode, k=k),
            store=store,
        )
        return [h.model_dump() for h in hits]
    finally:
        store.close()


@router.get("/projects/{project_id}/symbols")
async def search_project_symbols(
    project_id: uuid.UUID,
    request: Request,
    q: str = Query(default=""),
    session: AsyncSession = Depends(get_db_session),
) -> list[dict[str, Any]]:
    proj = await session.get(Project, project_id)
    if proj is None:
        raise NotFoundError("Project not found", code="project_not_found")
    store = _index_store_for(request, project_id)
    try:
        syms = store.find_symbols(q) if q else store.get_all_symbols()[:50]
        return [s.model_dump() for s in syms]
    finally:
        store.close()


@router.get("/projects/{project_id}/repomap")
async def get_project_repomap(
    project_id: uuid.UUID,
    request: Request,
    focus: str | None = None,
    budget: int = Query(default=1500, ge=100, le=8000),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    proj = await session.get(Project, project_id)
    if proj is None:
        raise NotFoundError("Project not found", code="project_not_found")
    ws = Path(proj.workspace_path)
    store = _index_store_for(request, project_id)
    try:
        focus_list = [f.strip() for f in focus.split(",") if f.strip()] if focus else None
        text = build_repo_map(
            workspace_root=ws, store=store, focus_files=focus_list, budget_tokens=budget
        )
        return {"repomap": text, "budget_tokens": budget}
    finally:
        store.close()


@router.get("/tasks/{task_id}/context")
async def get_task_context_snapshots(
    task_id: uuid.UUID,
    step: int | None = None,
    session: AsyncSession = Depends(get_db_session),
) -> list[dict[str, Any]]:
    task = await session.get(Task, task_id)
    if task is None:
        raise NotFoundError("Task not found", code="task_not_found")
    stmt = select(ContextSnapshot).where(ContextSnapshot.task_id == task_id)
    if step is not None:
        stmt = stmt.where(ContextSnapshot.step == step)
    rows = (await session.execute(stmt.order_by(col(ContextSnapshot.step)))).scalars().all()
    return [
        {
            "id": str(r.id),
            "step": r.step,
            "llm_call_id": r.llm_call_id,
            "report": r.report_json,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.get("/projects/{project_id}/pins")
async def list_pins(
    project_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session),
) -> list[dict[str, Any]]:
    rows = (
        (
            await session.execute(
                select(Pin).where(Pin.project_id == project_id).order_by(col(Pin.created_at))
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": str(r.id),
            "path": r.path,
            "start_line": r.start_line,
            "end_line": r.end_line,
            "task_id": str(r.task_id) if r.task_id else None,
        }
        for r in rows
    ]


@router.post("/projects/{project_id}/pins", status_code=201)
async def create_pin(
    project_id: uuid.UUID,
    body: PinCreateRequest,
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    if is_secret_file(body.path):
        raise BadRequestError("Cannot pin secret file", code="secret_file_rejected")
    pin = Pin(
        project_id=project_id,
        task_id=body.task_id,
        path=body.path,
        start_line=body.start_line,
        end_line=body.end_line,
    )
    session.add(pin)
    await session.commit()
    await session.refresh(pin)
    return {
        "id": str(pin.id),
        "path": pin.path,
        "start_line": pin.start_line,
        "end_line": pin.end_line,
    }


@router.delete("/projects/{project_id}/pins")
async def delete_pin(
    project_id: uuid.UUID,
    pin_id: uuid.UUID = Query(...),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, str]:
    pin = await session.get(Pin, pin_id)
    if pin is None or pin.project_id != project_id:
        raise NotFoundError("Pin not found", code="pin_not_found")
    await session.delete(pin)
    await session.commit()
    return {"status": "deleted"}


@router.get("/projects/{project_id}/memory")
async def get_project_memory(
    project_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session),
) -> list[dict[str, Any]]:
    entries = await list_project_memory(session, project_id)
    return [
        {
            "id": str(e.id),
            "kind": e.kind,
            "text": e.text,
            "provenance": e.provenance_json,
            "confidence": e.confidence,
            "status": e.status,
            "created_at": e.created_at.isoformat(),
        }
        for e in entries
    ]


@router.patch("/projects/{project_id}/memory")
async def add_or_update_memory(
    project_id: uuid.UUID,
    body: MemoryPatchRequest,
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    entry = await add_memory_entry(
        session,
        project_id=project_id,
        kind=body.kind,
        text=body.text,
        provenance={"source": "user_edit"},
        confidence=body.confidence,
        status="active",
        trusted=True,
    )
    return {
        "id": str(entry.id),
        "kind": entry.kind,
        "text": entry.text,
        "status": entry.status,
    }


@router.post("/projects/{project_id}/memory/{entry_id}/accept")
async def accept_memory_entry(
    project_id: uuid.UUID,
    entry_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    entry = await session.get(MemoryEntry, entry_id)
    if entry is None or entry.project_id != project_id:
        raise NotFoundError("Memory entry not found", code="memory_not_found")
    entry.status = "active"
    session.add(entry)
    await session.commit()
    return {"id": str(entry.id), "status": entry.status}


@router.post("/projects/{project_id}/memory/{entry_id}/reject")
async def reject_memory_entry(
    project_id: uuid.UUID,
    entry_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    entry = await session.get(MemoryEntry, entry_id)
    if entry is None or entry.project_id != project_id:
        raise NotFoundError("Memory entry not found", code="memory_not_found")
    entry.status = "superseded"
    session.add(entry)
    await session.commit()
    return {"id": str(entry.id), "status": entry.status}


@router.get("/settings/context", response_model=ContextSettingsPayload)
async def get_context_settings(request: Request) -> ContextSettingsPayload:
    saved = getattr(request.app.state, "context_settings", None)
    if isinstance(saved, ContextSettingsPayload):
        return saved
    return ContextSettingsPayload()


@router.put("/settings/context", response_model=ContextSettingsPayload)
async def put_context_settings(
    body: ContextSettingsPayload, request: Request
) -> ContextSettingsPayload:
    request.app.state.context_settings = body
    return body
