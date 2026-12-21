"""Redis-backed fair TaskQueue with per-tenant round-robin and distributed project locks."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from app.queue.base import QueuedTask

_RELEASE_LOCK_LUA = """
if redis.call("GET", KEYS[1]) == ARGV[1] then
    return redis.call("DEL", KEYS[1])
end
return 0
"""


class RedisTaskQueue:
    """Fair per-tenant Redis task queue with distributed per-project locks."""

    def __init__(
        self,
        redis_client: Any,
        *,
        max_per_tenant_concurrent: int = 4,
    ) -> None:
        self._redis = redis_client
        self._max_per_tenant = max_per_tenant_concurrent
        self._rr_index = 0

    @staticmethod
    def _tenant_key(org_id: uuid.UUID | None) -> str:
        return str(org_id) if org_id else "default"

    async def enqueue(self, item: QueuedTask) -> None:
        tenant = self._tenant_key(item.org_id)
        q_key = f"myeng:q:tenant:{tenant}"
        await self._redis.sadd("myeng:q:tenants", tenant)
        await self._redis.rpush(q_key, item.model_dump_json())

    async def dequeue(self, timeout_s: float = 1.0) -> QueuedTask | None:
        tenants_raw = await self._redis.smembers("myeng:q:tenants")
        tenants = sorted(t.decode("utf-8") if isinstance(t, bytes) else str(t) for t in tenants_raw)
        if not tenants:
            await asyncio.sleep(min(timeout_s, 0.25))
            return None

        n = len(tenants)
        for offset in range(n):
            idx = (self._rr_index + offset) % n
            tenant = tenants[idx]
            active_key = f"myeng:q:active:{tenant}"
            active_raw = await self._redis.get(active_key)
            active = int(active_raw or 0)
            if active >= self._max_per_tenant:
                continue
            q_key = f"myeng:q:tenant:{tenant}"
            raw = await self._redis.lpop(q_key)
            if raw is None:
                await self._redis.srem("myeng:q:tenants", tenant)
                continue
            self._rr_index = (idx + 1) % n
            payload = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
            item = QueuedTask.model_validate_json(payload)
            await self._redis.incr(active_key)
            await self._redis.set(f"myeng:q:task_tenant:{item.task_id}", tenant, ex=86400)
            return item

        await asyncio.sleep(min(timeout_s, 0.25))
        return None

    async def ack(self, task_id: uuid.UUID) -> None:
        key = f"myeng:q:task_tenant:{task_id}"
        tenant_raw = await self._redis.get(key)
        if tenant_raw is not None:
            tenant = (
                tenant_raw.decode("utf-8") if isinstance(tenant_raw, bytes) else str(tenant_raw)
            )
            active_key = f"myeng:q:active:{tenant}"
            val = await self._redis.decr(active_key)
            if int(val) < 0:
                await self._redis.set(active_key, 0)
            await self._redis.delete(key)

    async def depth(self) -> int:
        tenants_raw = await self._redis.smembers("myeng:q:tenants")
        total = 0
        for t in tenants_raw:
            tenant = t.decode("utf-8") if isinstance(t, bytes) else str(t)
            total += int(await self._redis.llen(f"myeng:q:tenant:{tenant}"))
        return total

    async def acquire_project_lock(
        self, project_id: uuid.UUID, owner: str, ttl_s: int = 300
    ) -> bool:
        ok = await self._redis.set(f"myeng:lock:project:{project_id}", owner, nx=True, ex=ttl_s)
        return bool(ok)

    async def release_project_lock(self, project_id: uuid.UUID, owner: str) -> None:
        await self._redis.eval(_RELEASE_LOCK_LUA, 1, f"myeng:lock:project:{project_id}", owner)
