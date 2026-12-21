"""In-process TaskQueue for local mode."""

from __future__ import annotations

import asyncio
import uuid

from app.queue.base import QueuedTask


class InProcessTaskQueue:
    """Asyncio queue and in-memory project locks for single-process local mode."""

    def __init__(self) -> None:
        self._queue: asyncio.Queue[QueuedTask] = asyncio.Queue()
        self._project_locks: dict[uuid.UUID, str] = {}
        self._lock = asyncio.Lock()

    async def enqueue(self, item: QueuedTask) -> None:
        await self._queue.put(item)

    async def dequeue(self, timeout_s: float = 1.0) -> QueuedTask | None:
        try:
            return await asyncio.wait_for(self._queue.get(), timeout=timeout_s)
        except TimeoutError:
            return None

    async def ack(self, task_id: uuid.UUID) -> None:
        _ = task_id

    async def depth(self) -> int:
        return self._queue.qsize()

    async def acquire_project_lock(
        self, project_id: uuid.UUID, owner: str, ttl_s: int = 300
    ) -> bool:
        _ = ttl_s
        async with self._lock:
            if project_id in self._project_locks:
                return False
            self._project_locks[project_id] = owner
            return True

    async def release_project_lock(self, project_id: uuid.UUID, owner: str) -> None:
        async with self._lock:
            if self._project_locks.get(project_id) == owner:
                self._project_locks.pop(project_id, None)
