"""Standalone task worker process (`python -m app.worker`) with leases and graceful drain."""

from __future__ import annotations

import asyncio
import contextlib
import signal
import uuid

import structlog

from app.config import Settings, validate_runtime_config
from app.core.events import EventBus
from app.core.leases import LeaseManager
from app.core.task_manager import TaskManager
from app.db.models import Project
from app.db.session import create_engine_from_settings, create_session_factory
from app.llm.registry import ModelRegistry
from app.logging import configure_logging
from app.queue.base import QueuedTask, TaskQueue
from app.queue.in_process import InProcessTaskQueue
from app.queue.redis_queue import RedisTaskQueue
from app.sandbox.manager import SandboxManager
from app.sandbox.policies import CommandPolicy
from app.tools.registry import create_default_registry

logger = structlog.get_logger("app.worker")


class WorkerRunner:
    """Consumes tasks from TaskQueue, holds heartbeat-renewed leases, and drains on shutdown."""

    def __init__(
        self,
        *,
        settings: Settings,
        queue: TaskQueue,
        lease_manager: LeaseManager,
        task_manager: TaskManager,
        session_factory: object,
        worker_id: str | None = None,
    ) -> None:
        self.worker_id = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
        self._settings = settings
        self._queue = queue
        self._leases = lease_manager
        self._task_manager = task_manager
        self._session_factory = session_factory
        self._stopping = asyncio.Event()

    def request_stop(self) -> None:
        self._stopping.set()

    async def process_one(self, item: QueuedTask) -> None:
        """Acquire project lock and lease, run task, renew heartbeat, and release."""
        locked = await self._queue.acquire_project_lock(item.project_id, self.worker_id)
        if not locked:
            # Re-enqueue if another worker holds the project lock
            await asyncio.sleep(0.2)
            await self._queue.enqueue(item)
            return

        token = await self._leases.acquire_lease(item.task_id, self.worker_id)
        hb_stop = asyncio.Event()

        async def _heartbeat() -> None:
            while not hb_stop.is_set():
                await asyncio.sleep(max(1, self._settings.worker_heartbeat_s))
                if hb_stop.is_set():
                    break
                ok = await self._leases.renew_lease(item.task_id, self.worker_id, token)
                if not ok:
                    logger.warning(
                        "worker_lease_lost", task_id=str(item.task_id), worker_id=self.worker_id
                    )
                    await self._task_manager.cancel_task(item.task_id)
                    break

        hb_task = asyncio.create_task(_heartbeat())
        try:
            async with self._session_factory() as session:  # type: ignore[operator]
                project = await session.get(Project, item.project_id)
                if project is None:
                    logger.error("worker_project_missing", project_id=str(item.project_id))
                    return
            await self._task_manager.execute_queued_task(item)
        finally:
            hb_stop.set()
            hb_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await hb_task
            await self._leases.release_lease(item.task_id, self.worker_id, token)
            await self._queue.release_project_lock(item.project_id, self.worker_id)
            await self._queue.ack(item.task_id)

    async def run_forever(self) -> None:
        """Main worker loop until request_stop() is called."""
        logger.info("worker_started", worker_id=self.worker_id)
        while not self._stopping.is_set():
            await self._leases.reap_expired_leases(
                recovery_policy=self._settings.worker_recovery_policy
            )
            item = await self._queue.dequeue(timeout_s=1.0)
            if item is not None:
                await self.process_one(item)
        logger.info("worker_draining", worker_id=self.worker_id)
        await self._task_manager.shutdown()
        logger.info("worker_stopped", worker_id=self.worker_id)


async def _amain() -> None:
    settings = Settings()
    configure_logging(settings.log_level)
    validate_runtime_config(settings)

    redis_client = None
    queue: TaskQueue
    if settings.redis_url:
        import redis.asyncio as aioredis

        redis_client = aioredis.from_url(settings.redis_url)
        queue = RedisTaskQueue(redis_client)
    else:
        queue = InProcessTaskQueue()

    engine = create_engine_from_settings(settings)
    session_factory = create_session_factory(engine)
    event_bus = EventBus(
        session_factory, coalesce_ms=settings.event_coalesce_ms, redis_client=redis_client
    )
    sandbox_manager = SandboxManager(settings)
    task_manager = TaskManager(
        settings=settings,
        session_factory=session_factory,
        model_registry=ModelRegistry(),
        event_bus=event_bus,
        sandbox_manager=sandbox_manager,
        tool_registry=create_default_registry(),
        command_policy=CommandPolicy(),
    )
    leases = LeaseManager(session_factory, lease_ttl_s=settings.worker_lease_ttl_s)
    runner = WorkerRunner(
        settings=settings,
        queue=queue,
        lease_manager=leases,
        task_manager=task_manager,
        session_factory=session_factory,
    )

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, runner.request_stop)

    try:
        await runner.run_forever()
    finally:
        await sandbox_manager.shutdown()
        if redis_client is not None:
            await redis_client.aclose()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(_amain())
