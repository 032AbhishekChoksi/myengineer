"""Typed task event models and EventBus with atomic seq assignment and delta coalescing."""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

import structlog
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlmodel import select

from app.db.models import Event

logger = structlog.get_logger("app.core.events")


# ---------------------------------------------------------------------------
# Typed Event Union (discriminated on `type`)
# ---------------------------------------------------------------------------


class TaskStartedEvent(BaseModel):
    type: Literal["task_started"] = "task_started"
    project_id: str
    goal: str
    model: str


class ThoughtDeltaEvent(BaseModel):
    type: Literal["thought_delta"] = "thought_delta"
    step: int
    delta: str


class AssistantMessageEvent(BaseModel):
    type: Literal["assistant_message"] = "assistant_message"
    step: int
    content: str


class ToolCallStartedEvent(BaseModel):
    type: Literal["tool_call_started"] = "tool_call_started"
    step: int
    tool_call_id: str
    tool_name: str
    args: dict[str, Any] = Field(default_factory=dict)


class ToolOutputDeltaEvent(BaseModel):
    type: Literal["tool_output_delta"] = "tool_output_delta"
    step: int
    tool_call_id: str
    stream: Literal["stdout", "stderr"] = "stdout"
    delta: str


class ToolCallFinishedEvent(BaseModel):
    type: Literal["tool_call_finished"] = "tool_call_finished"
    step: int
    tool_call_id: str
    tool_name: str
    is_error: bool = False
    duration_ms: int = 0
    content_preview: str = ""
    commit_sha: str | None = None


class FileChangedEvent(BaseModel):
    type: Literal["file_changed"] = "file_changed"
    step: int
    path: str
    kind: Literal["create", "modify", "delete"]
    diff_text: str = ""


class ApprovalRequestedEvent(BaseModel):
    type: Literal["approval_requested"] = "approval_requested"
    step: int
    approval_id: str
    tool_call_id: str
    tool_name: str
    args: dict[str, Any] = Field(default_factory=dict)
    risk: str = "dangerous"
    reason: str = ""


class ApprovalResolvedEvent(BaseModel):
    type: Literal["approval_resolved"] = "approval_resolved"
    step: int
    approval_id: str
    tool_call_id: str
    decision: Literal["approved", "denied", "expired"]
    reason: str | None = None


class UsageUpdateEvent(BaseModel):
    type: Literal["usage_update"] = "usage_update"
    step: int
    input_tokens: int
    output_tokens: int
    total_input_tokens: int
    total_output_tokens: int
    cost_usd: float


class BudgetWarningEvent(BaseModel):
    type: Literal["budget_warning"] = "budget_warning"
    metric: str
    current: float
    limit: float
    message: str


class ErrorEvent(BaseModel):
    type: Literal["error"] = "error"
    code: str
    message: str
    step: int | None = None


class TaskFinishedEvent(BaseModel):
    type: Literal["task_finished"] = "task_finished"
    status: str
    summary: str | None = None
    error: str | None = None
    step_count: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0


AgentEvent = Annotated[
    TaskStartedEvent
    | ThoughtDeltaEvent
    | AssistantMessageEvent
    | ToolCallStartedEvent
    | ToolOutputDeltaEvent
    | ToolCallFinishedEvent
    | FileChangedEvent
    | ApprovalRequestedEvent
    | ApprovalResolvedEvent
    | UsageUpdateEvent
    | BudgetWarningEvent
    | ErrorEvent
    | TaskFinishedEvent,
    Field(discriminator="type"),
]


class EventEnvelope(BaseModel):
    """Wire/persisted envelope for a task event."""

    v: int = 1
    seq: int
    type: str
    ts: datetime
    payload: dict[str, Any]


class ProjectChannelEvent(BaseModel):
    """Lightweight event broadcast on WS /api/ws/projects/{id}."""

    v: int = 1
    type: Literal["task_status_changed", "files_changed"]
    ts: datetime
    payload: dict[str, Any]


# ---------------------------------------------------------------------------
# EventBus
# ---------------------------------------------------------------------------


class EventBus:
    """Persists task events with atomic monotonic seq and fans out to live subscribers."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        coalesce_ms: int = 50,
    ) -> None:
        self._session_factory = session_factory
        self._coalesce_s = max(0.0, coalesce_ms / 1000.0)
        self._task_locks: dict[uuid.UUID, asyncio.Lock] = {}
        self._seq_cache: dict[uuid.UUID, int] = {}
        self._subscribers: dict[uuid.UUID, set[asyncio.Queue[EventEnvelope]]] = {}
        self._project_subscribers: dict[uuid.UUID, set[asyncio.Queue[ProjectChannelEvent]]] = {}

        # Delta coalescing buffers per task:
        # thought buffer: (step, chunks)
        self._thought_buf: dict[uuid.UUID, tuple[int, list[str]]] = {}
        # output buffer: (step, tool_call_id, stream, chunks)
        self._output_buf: dict[
            uuid.UUID, tuple[int, str, Literal["stdout", "stderr"], list[str]]
        ] = {}
        self._flush_tasks: dict[uuid.UUID, asyncio.Task[None]] = {}

    def _lock_for(self, task_id: uuid.UUID) -> asyncio.Lock:
        lock = self._task_locks.get(task_id)
        if lock is None:
            lock = asyncio.Lock()
            self._task_locks[task_id] = lock
        return lock

    def subscribe(self, task_id: uuid.UUID, maxsize: int = 1000) -> asyncio.Queue[EventEnvelope]:
        """Register a bounded queue for live task events."""
        q: asyncio.Queue[EventEnvelope] = asyncio.Queue(maxsize=maxsize)
        self._subscribers.setdefault(task_id, set()).add(q)
        return q

    def unsubscribe(self, task_id: uuid.UUID, q: asyncio.Queue[EventEnvelope]) -> None:
        """Remove a live task subscriber queue."""
        subs = self._subscribers.get(task_id)
        if subs is not None:
            subs.discard(q)
            if not subs:
                self._subscribers.pop(task_id, None)

    def subscribe_project(
        self, project_id: uuid.UUID, maxsize: int = 256
    ) -> asyncio.Queue[ProjectChannelEvent]:
        """Register a bounded queue for lightweight project-level updates."""
        q: asyncio.Queue[ProjectChannelEvent] = asyncio.Queue(maxsize=maxsize)
        self._project_subscribers.setdefault(project_id, set()).add(q)
        return q

    def unsubscribe_project(
        self, project_id: uuid.UUID, q: asyncio.Queue[ProjectChannelEvent]
    ) -> None:
        """Remove a project-level subscriber queue."""
        subs = self._project_subscribers.get(project_id)
        if subs is not None:
            subs.discard(q)
            if not subs:
                self._project_subscribers.pop(project_id, None)

    def emit_project_event(
        self,
        project_id: uuid.UUID,
        event_type: Literal["task_status_changed", "files_changed"],
        payload: dict[str, Any],
    ) -> None:
        """Fan out a lightweight project event to subscribed WebSocket clients."""
        subs = list(self._project_subscribers.get(project_id, ()))
        if not subs:
            return
        frame = ProjectChannelEvent(type=event_type, ts=datetime.now(UTC), payload=payload)
        for q in subs:
            if q.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    q.get_nowait()
            with contextlib.suppress(asyncio.QueueFull):
                q.put_nowait(frame)

    async def _persist_and_fanout(self, task_id: uuid.UUID, event: AgentEvent) -> EventEnvelope:
        payload = event.model_dump(exclude={"type"})
        async with self._lock_for(task_id):
            if task_id not in self._seq_cache:
                async with self._session_factory() as session:
                    res = await session.execute(
                        select(func.max(Event.seq)).where(Event.task_id == task_id)
                    )
                    max_seq = res.scalar_one_or_none()
                    self._seq_cache[task_id] = int(max_seq or 0)

            next_seq = self._seq_cache[task_id] + 1
            self._seq_cache[task_id] = next_seq

            now = datetime.now(UTC)
            row = Event(
                task_id=task_id,
                seq=next_seq,
                type=event.type,
                payload_json=payload,
                created_at=now,
            )
            async with self._session_factory() as session:
                session.add(row)
                await session.commit()

            envelope = EventEnvelope(
                v=1,
                seq=next_seq,
                type=event.type,
                ts=now,
                payload=payload,
            )
            for q in list(self._subscribers.get(task_id, ())):
                if q.full():
                    # Slow-consumer marker: put None? No, let caller/WS drop slow consumer
                    logger.warning("event_subscriber_queue_full", task_id=str(task_id))
                    continue
                q.put_nowait(envelope)
            return envelope

    async def _flush_buffers(self, task_id: uuid.UUID) -> None:
        thought = self._thought_buf.pop(task_id, None)
        if thought is not None:
            step, chunks = thought
            if chunks:
                await self._persist_and_fanout(
                    task_id, ThoughtDeltaEvent(step=step, delta="".join(chunks))
                )

        output = self._output_buf.pop(task_id, None)
        if output is not None:
            step, tc_id, stream_name, chunks = output
            if chunks:
                await self._persist_and_fanout(
                    task_id,
                    ToolOutputDeltaEvent(
                        step=step,
                        tool_call_id=tc_id,
                        stream=stream_name,
                        delta="".join(chunks),
                    ),
                )

    def _schedule_flush(self, task_id: uuid.UUID) -> None:
        existing = self._flush_tasks.get(task_id)
        if existing is not None and not existing.done():
            return

        async def _delayed() -> None:
            await asyncio.sleep(self._coalesce_s)
            await asyncio.shield(self._flush_buffers(task_id))

        self._flush_tasks[task_id] = asyncio.create_task(_delayed())

    async def flush(self, task_id: uuid.UUID) -> None:
        """Immediately flush any coalesced delta events for task_id."""
        pending = self._flush_tasks.pop(task_id, None)
        if pending is not None and not pending.done():
            pending.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await pending
        await self._flush_buffers(task_id)

    async def emit(self, task_id: uuid.UUID, event: AgentEvent) -> EventEnvelope | None:
        """Emit an event, coalescing high-volume deltas within the configured window."""
        if self._coalesce_s > 0 and isinstance(event, ThoughtDeltaEvent):
            cur = self._thought_buf.get(task_id)
            if cur is not None and cur[0] == event.step:
                cur[1].append(event.delta)
            else:
                await self.flush(task_id)
                self._thought_buf[task_id] = (event.step, [event.delta])
            self._schedule_flush(task_id)
            return None

        if self._coalesce_s > 0 and isinstance(event, ToolOutputDeltaEvent):
            cur_out = self._output_buf.get(task_id)
            if (
                cur_out is not None
                and cur_out[0] == event.step
                and cur_out[1] == event.tool_call_id
                and cur_out[2] == event.stream
            ):
                cur_out[3].append(event.delta)
            else:
                await self.flush(task_id)
                self._output_buf[task_id] = (
                    event.step,
                    event.tool_call_id,
                    event.stream,
                    [event.delta],
                )
            self._schedule_flush(task_id)
            return None

        # Non-delta event: flush any buffered deltas first to preserve strict causal ordering
        await self.flush(task_id)
        return await self._persist_and_fanout(task_id, event)

    async def get_events(
        self, task_id: uuid.UUID, *, after_seq: int = 0, limit: int = 500
    ) -> list[EventEnvelope]:
        """Load persisted events for replay with seq > after_seq."""
        async with self._session_factory() as session:
            stmt = (
                select(Event)
                .where(Event.task_id == task_id, Event.seq > after_seq)
                .order_by(Event.seq)  # type: ignore[arg-type]
                .limit(limit)
            )
            res = await session.execute(stmt)
            rows = res.scalars().all()
            return [
                EventEnvelope(
                    v=1,
                    seq=row.seq,
                    type=row.type,
                    ts=row.created_at,
                    payload=row.payload_json,
                )
                for row in rows
            ]
