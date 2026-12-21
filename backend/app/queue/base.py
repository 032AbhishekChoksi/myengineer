"""TaskQueue protocol and payload schema."""

from __future__ import annotations

import uuid
from typing import Any, Protocol

from pydantic import BaseModel, Field


class QueuedTask(BaseModel):
    """Serializable task dispatch message."""

    task_id: uuid.UUID
    project_id: uuid.UUID
    org_id: uuid.UUID | None = None
    goal: str
    model: str
    budgets: dict[str, Any] = Field(default_factory=dict)
    orchestrated: bool = False
    forced_intent: str | None = None
    parent_task_id: uuid.UUID | None = None


class TaskQueue(Protocol):
    """Queue interface implemented by InProcessTaskQueue and RedisTaskQueue."""

    async def enqueue(self, item: QueuedTask) -> None: ...

    async def dequeue(self, timeout_s: float = 1.0) -> QueuedTask | None: ...

    async def ack(self, task_id: uuid.UUID) -> None: ...

    async def depth(self) -> int: ...

    async def acquire_project_lock(
        self, project_id: uuid.UUID, owner: str, ttl_s: int = 300
    ) -> bool: ...

    async def release_project_lock(self, project_id: uuid.UUID, owner: str) -> None: ...
