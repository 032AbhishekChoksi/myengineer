"""Pydantic schemas for message endpoints."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.db.models import MessageRole


class MessageCreate(BaseModel):
    """Payload to create a message in a project."""

    role: MessageRole = MessageRole.USER
    content: str = Field(min_length=1, max_length=100_000)
    model: str | None = Field(default=None, max_length=128)


class MessageResponse(BaseModel):
    """Serialized message representation."""

    id: uuid.UUID
    project_id: uuid.UUID
    role: str
    content: str
    model: str | None
    is_partial: bool
    input_tokens: int | None
    output_tokens: int | None
    cost_usd: float | None
    created_at: datetime


class MessagePageResponse(BaseModel):
    """Cursor-paginated list of messages."""

    items: list[MessageResponse]
    next_cursor: str | None
    has_more: bool
