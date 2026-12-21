"""Project message endpoints with optional Phase 4 routing."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.authz.deps import authorize_project, require_permission
from app.authz.policy import Principal
from app.core.task_manager import TaskManager
from app.db.models import Task
from app.deps import (
    get_db_session,
    get_message_service,
    get_model_registry,
    get_task_manager,
)
from app.llm.registry import ModelRegistry
from app.schemas.message import MessageCreate, MessagePageResponse, MessageResponse
from app.services.message_service import MessageService

router = APIRouter(prefix="/api/projects/{project_id}/messages", tags=["messages"])


@router.get("", response_model=MessagePageResponse)
async def list_messages(
    project_id: uuid.UUID,
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    principal: Principal = Depends(require_permission("messages.read")),
    session: AsyncSession = Depends(get_db_session),
    service: MessageService = Depends(get_message_service),
) -> MessagePageResponse:
    """List messages for a project with cursor pagination."""
    await authorize_project(session, principal, project_id, "messages.read")
    return await service.list_messages(project_id, cursor=cursor, limit=limit)


@router.post("", response_model=None, status_code=status.HTTP_201_CREATED)
async def create_message(
    project_id: uuid.UUID,
    payload: MessageCreate,
    route: bool = Query(default=False),
    principal: Principal = Depends(require_permission("messages.create")),
    service: MessageService = Depends(get_message_service),
    session: AsyncSession = Depends(get_db_session),
    registry: ModelRegistry = Depends(get_model_registry),
    manager: TaskManager = Depends(get_task_manager),
) -> MessageResponse | dict[str, Any]:
    """Persist a message in a project; when route=true, routes to a task or user note."""
    project = await authorize_project(session, principal, project_id, "messages.create")
    saved = await service.create_message(project_id, payload)
    if not route:
        return saved

    # If a task is already running on this project, queue as a mid-task user note
    if manager.is_project_running(project_id):
        stmt = (
            select(Task)
            .where(Task.project_id == project_id)
            .order_by(Task.created_at.desc())  # type: ignore[attr-defined]
            .limit(1)
        )
        active = (await session.execute(stmt)).scalar_one_or_none()
        if active is not None:
            note = await manager.queue_user_note(task_id=active.id, content=payload.content)
            return {"message": saved.model_dump(), "task": None, "queued_note_id": str(note.id)}

    # Link to most recent finished task as parent_task_id for follow-up context
    prev_stmt = (
        select(Task)
        .where(Task.project_id == project_id)
        .order_by(Task.created_at.desc())  # type: ignore[attr-defined]
        .limit(1)
    )
    prev_task = (await session.execute(prev_stmt)).scalar_one_or_none()

    model = payload.model or registry.get_role_candidates("coding")[0]
    task = await manager.start_task(
        project=project,
        goal=payload.content,
        model=model,
        orchestrated=True,
        parent_task_id=prev_task.id if prev_task else None,
    )
    return {"message": saved.model_dump(), "task": task.model_dump(), "direct_reply": None}
