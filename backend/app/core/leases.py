"""Distributed worker leases, fencing tokens, and expired lease recovery."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlmodel import select

from app.db.models import Task, TaskStatus, WorkerLease, utcnow


class FencingError(RuntimeError):
    """Raised when a zombie worker attempts a state write with a stale fencing token."""


def _as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


class LeaseManager:
    """Manages heartbeat-renewed worker leases and monotonic fencing tokens."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        lease_ttl_s: int = 60,
    ) -> None:
        self._session_factory = session_factory
        self._lease_ttl_s = lease_ttl_s

    async def acquire_lease(self, task_id: uuid.UUID, worker_id: str) -> int:
        """Acquire or take over an expired lease, returning the new fencing token."""
        now = utcnow()
        expires = now + timedelta(seconds=self._lease_ttl_s)
        async with self._session_factory() as session:
            existing = await session.get(WorkerLease, task_id)
            task = await session.get(Task, task_id)
            if existing is None:
                token = (task.fencing_token if task else 0) + 1
                lease = WorkerLease(
                    task_id=task_id,
                    worker_id=worker_id,
                    fencing_token=token,
                    acquired_at=now,
                    heartbeat_at=now,
                    expires_at=expires,
                )
                session.add(lease)
            else:
                if _as_utc(existing.expires_at) > now and existing.worker_id != worker_id:
                    raise FencingError(
                        f"Task {task_id} is currently leased by {existing.worker_id}"
                    )
                token = max(existing.fencing_token, task.fencing_token if task else 0) + 1
                existing.worker_id = worker_id
                existing.fencing_token = token
                existing.acquired_at = now
                existing.heartbeat_at = now
                existing.expires_at = expires
                session.add(existing)

            if task is not None:
                task.fencing_token = token
                session.add(task)
            await session.commit()
            return token

    async def renew_lease(self, task_id: uuid.UUID, worker_id: str, fencing_token: int) -> bool:
        """Renew lease heartbeat if worker still holds the matching fencing token."""
        now = utcnow()
        expires = now + timedelta(seconds=self._lease_ttl_s)
        async with self._session_factory() as session:
            lease = await session.get(WorkerLease, task_id)
            if (
                lease is None
                or lease.worker_id != worker_id
                or lease.fencing_token != fencing_token
                or _as_utc(lease.expires_at) <= now
            ):
                return False
            lease.heartbeat_at = now
            lease.expires_at = expires
            session.add(lease)
            await session.commit()
            return True

    async def fenced_task_update(
        self,
        task_id: uuid.UUID,
        fencing_token: int,
        **fields: object,
    ) -> None:
        """Atomically update Task only if `tasks.fencing_token == fencing_token`."""
        async with self._session_factory() as session:
            stmt = (
                update(Task)
                .where(Task.id == task_id, Task.fencing_token == fencing_token)  # type: ignore[arg-type]
                .values(**fields)
            )
            res = await session.execute(stmt)
            await session.commit()
            if (res.rowcount or 0) == 0:  # type: ignore[attr-defined]
                raise FencingError(
                    f"Stale fencing token {fencing_token} rejected for task {task_id}"
                )

    async def release_lease(self, task_id: uuid.UUID, worker_id: str, fencing_token: int) -> None:
        """Release lease if still owned by worker_id + fencing_token."""
        async with self._session_factory() as session:
            lease = await session.get(WorkerLease, task_id)
            if (
                lease is not None
                and lease.worker_id == worker_id
                and lease.fencing_token == fencing_token
            ):
                await session.delete(lease)
                await session.commit()

    async def reap_expired_leases(
        self,
        *,
        recovery_policy: Literal["interrupt", "resume_from_last_step"] = "interrupt",
    ) -> list[uuid.UUID]:
        """Reclaim expired leases and mark or re-queue tasks per recovery_policy."""
        now = utcnow()
        recovered: list[uuid.UUID] = []
        async with self._session_factory() as session:
            rows = (
                (
                    await session.execute(
                        select(WorkerLease).where(WorkerLease.expires_at <= now)
                    )
                )
                .scalars()
                .all()
            )
            for lease in rows:
                task = await session.get(Task, lease.task_id)
                if task is not None and task.status in {
                    TaskStatus.RUNNING.value,
                    TaskStatus.QUEUED.value,
                }:
                    if recovery_policy == "resume_from_last_step" and task.plan_version > 0:
                        task.status = TaskStatus.QUEUED.value
                        task.state = "queued"
                    else:
                        task.status = TaskStatus.INTERRUPTED.value
                        task.state = TaskStatus.INTERRUPTED.value
                        task.ended_at = now
                        task.error = "Worker lease expired"
                    # Bump fencing token so zombie worker cannot write
                    task.fencing_token += 1
                    session.add(task)
                    recovered.append(task.id)
                await session.delete(lease)
            await session.commit()
        return recovered
