"""Project message endpoints."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, status

from app.deps import get_message_service
from app.schemas.message import MessageCreate, MessagePageResponse, MessageResponse
from app.services.message_service import MessageService

router = APIRouter(prefix="/api/projects/{project_id}/messages", tags=["messages"])


@router.get("", response_model=MessagePageResponse)
async def list_messages(
    project_id: uuid.UUID,
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    service: MessageService = Depends(get_message_service),
) -> MessagePageResponse:
    """List messages for a project with cursor pagination."""
    return await service.list_messages(project_id, cursor=cursor, limit=limit)


@router.post("", response_model=MessageResponse, status_code=status.HTTP_201_CREATED)
async def create_message(
    project_id: uuid.UUID,
    payload: MessageCreate,
    service: MessageService = Depends(get_message_service),
) -> MessageResponse:
    """Persist a message in a project."""
    return await service.create_message(project_id, payload)
