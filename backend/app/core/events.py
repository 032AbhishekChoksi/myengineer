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
from app.security.redactor import Redactor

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


# --- Phase 4 Events ---


class AgentStartedEvent(BaseModel):
    type: Literal["agent_started"] = "agent_started"
    agent: str
    role: str
    prompt_version: str


class AgentFinishedEvent(BaseModel):
    type: Literal["agent_finished"] = "agent_finished"
    agent: str
    prompt_version: str
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    success: bool = True
    error: str | None = None


class RouteDecidedEvent(BaseModel):
    type: Literal["route_decided"] = "route_decided"
    intent: str
    confidence: float
    requires_plan: bool
    needs_research: bool
    needs_clarification: bool
    tool_allowlist: list[str] = Field(default_factory=list)
    rationale: str = ""


class PlanCreatedEvent(BaseModel):
    type: Literal["plan_created"] = "plan_created"
    version: int
    goal: str
    steps: list[dict[str, Any]] = Field(default_factory=list)
    created_by: str = "planner"


class PlanRevisedEvent(BaseModel):
    type: Literal["plan_revised"] = "plan_revised"
    version: int
    trigger: str
    steps: list[dict[str, Any]] = Field(default_factory=list)
    created_by: str = "replan"


class PlanApprovalRequestedEvent(BaseModel):
    type: Literal["plan_approval_requested"] = "plan_approval_requested"
    version: int


class StepStartedEvent(BaseModel):
    type: Literal["step_started"] = "step_started"
    plan_step_id: str
    title: str
    kind: str


class StepFinishedEvent(BaseModel):
    type: Literal["step_finished"] = "step_finished"
    plan_step_id: str
    status: str
    summary: str | None = None
    error: str | None = None
    duration_ms: int = 0


class ClarificationRequestedEvent(BaseModel):
    type: Literal["clarification_requested"] = "clarification_requested"
    clarification_id: str
    question: str
    options: list[str] = Field(default_factory=list)


class ClarificationAnsweredEvent(BaseModel):
    type: Literal["clarification_answered"] = "clarification_answered"
    clarification_id: str
    answer: str


class UserNoteQueuedEvent(BaseModel):
    type: Literal["user_note_queued"] = "user_note_queued"
    note_id: str
    content: str


class UserNoteDeliveredEvent(BaseModel):
    type: Literal["user_note_delivered"] = "user_note_delivered"
    note_id: str
    content: str


class ProjectBriefUpdatedEvent(BaseModel):
    type: Literal["project_brief_updated"] = "project_brief_updated"
    project_id: str
    brief_text: str


# --- Phase 5 Events ---


class SearchStartedEvent(BaseModel):
    type: Literal["search_started"] = "search_started"
    query: str
    provider: str


class SearchResultsEvent(BaseModel):
    type: Literal["search_results"] = "search_results"
    query: str
    provider: str
    result_count: int
    from_cache: bool = False
    results: list[dict[str, Any]] = Field(default_factory=list)


class PageFetchStartedEvent(BaseModel):
    type: Literal["page_fetch_started"] = "page_fetch_started"
    url: str
    method: str = "static"


class PageFetchFinishedEvent(BaseModel):
    type: Literal["page_fetch_finished"] = "page_fetch_finished"
    url: str
    status: int
    from_cache: bool = False
    method: str = "static"
    error: str | None = None


class ExtractionFinishedEvent(BaseModel):
    type: Literal["extraction_finished"] = "extraction_finished"
    source_id: str
    url: str
    title: str
    word_count: int
    quality_score: float
    chunk_count: int


class UntrustedContentFlaggedEvent(BaseModel):
    type: Literal["untrusted_content_flagged"] = "untrusted_content_flagged"
    source_id: str
    url: str
    flags: list[str] = Field(default_factory=list)


class ResearchStartedEvent(BaseModel):
    type: Literal["research_started"] = "research_started"
    question: str
    depth: str = "standard"


class ResearchNotesEvent(BaseModel):
    type: Literal["research_notes"] = "research_notes"
    note_id: str
    question: str
    confidence: float
    unsupported_claims_removed: int = 0
    notes: dict[str, Any] = Field(default_factory=dict)


class SourcesUpdatedEvent(BaseModel):
    type: Literal["sources_updated"] = "sources_updated"
    count: int


class BrowserSessionStartedEvent(BaseModel):
    type: Literal["browser_session_started"] = "browser_session_started"
    session_id: str


class BrowserFrameEvent(BaseModel):
    type: Literal["browser_frame"] = "browser_frame"
    session_id: str
    url: str
    image_b64: str


class BrowserActionEvent(BaseModel):
    type: Literal["browser_action"] = "browser_action"
    session_id: str
    action: str
    detail: str = ""


class BrowserSessionClosedEvent(BaseModel):
    type: Literal["browser_session_closed"] = "browser_session_closed"
    session_id: str
    reason: str = "closed"


# --- Phase 6 Events ---


class ProfileDetectedEvent(BaseModel):
    type: Literal["profile_detected"] = "profile_detected"
    languages: list[str] = Field(default_factory=list)
    test_framework: str | None = None
    confidence: float = 0.0


class BaselineStartedEvent(BaseModel):
    type: Literal["baseline_started"] = "baseline_started"
    commit_sha: str | None = None


class BaselineFinishedEvent(BaseModel):
    type: Literal["baseline_finished"] = "baseline_finished"
    partial: bool = False
    failure_count: int = 0
    summary: str = ""


class VerificationStartedEvent(BaseModel):
    type: Literal["verification_started"] = "verification_started"
    run_id: str
    kind: str
    command: str


class VerificationOutputDeltaEvent(BaseModel):
    type: Literal["verification_output_delta"] = "verification_output_delta"
    run_id: str
    stream: str
    delta: str


class VerificationFinishedEvent(BaseModel):
    type: Literal["verification_finished"] = "verification_finished"
    run_id: str
    kind: str
    status: str
    summary: str
    duration_ms: int = 0
    failure_count: int = 0
    flaky_suspected: bool = False
    environment_issue: bool = False


class DebugLoopStartedEvent(BaseModel):
    type: Literal["debug_loop_started"] = "debug_loop_started"
    failure_id: str
    failure_name: str
    max_attempts: int


class DiagnosisSubmittedEvent(BaseModel):
    type: Literal["diagnosis_submitted"] = "diagnosis_submitted"
    attempt_no: int
    chosen_hypothesis: str
    planned_change: str
    risk: str = "low"


class FixAttemptStartedEvent(BaseModel):
    type: Literal["fix_attempt_started"] = "fix_attempt_started"
    failure_id: str
    attempt_no: int


class FixAttemptFinishedEvent(BaseModel):
    type: Literal["fix_attempt_finished"] = "fix_attempt_finished"
    failure_id: str
    attempt_no: int
    outcome: str
    summary: str = ""


class AttemptRolledBackEvent(BaseModel):
    type: Literal["attempt_rolled_back"] = "attempt_rolled_back"
    attempt_no: int
    commit_sha: str | None = None
    reason: str = ""


class IntegrityFlagRaisedEvent(BaseModel):
    type: Literal["integrity_flag_raised"] = "integrity_flag_raised"
    flag_id: str
    kind: str
    file: str
    detail: str


class RegressionDetectedEvent(BaseModel):
    type: Literal["regression_detected"] = "regression_detected"
    new_failure_count: int
    names: list[str] = Field(default_factory=list)


class FlakyTestDetectedEvent(BaseModel):
    type: Literal["flaky_test_detected"] = "flaky_test_detected"
    run_id: str
    command: str
    failure_names: list[str] = Field(default_factory=list)


class ProcessStartedEvent(BaseModel):
    type: Literal["process_started"] = "process_started"
    name: str
    command: str
    port: int | None = None


class ProcessLogDeltaEvent(BaseModel):
    type: Literal["process_log_delta"] = "process_log_delta"
    name: str
    stream: str = "stdout"
    delta: str


class ProcessStoppedEvent(BaseModel):
    type: Literal["process_stopped"] = "process_stopped"
    name: str
    exit_code: int | None = None


class FailureReportCreatedEvent(BaseModel):
    type: Literal["failure_report_created"] = "failure_report_created"
    failure_id: str
    attempts_used: int
    summary: str


class FinalGateResultEvent(BaseModel):
    type: Literal["final_gate_result"] = "final_gate_result"
    passed: bool
    new_failures: int = 0
    still_failing: int = 0
    fixed: int = 0
    integrity_flags: int = 0


class SelfReviewFinishedEvent(BaseModel):
    type: Literal["self_review_finished"] = "self_review_finished"
    findings: list[str] = Field(default_factory=list)
    approved: bool = True


# --- Phase 7 Events ---


class IndexStartedEvent(BaseModel):
    type: Literal["index_started"] = "index_started"
    project_id: str
    files_total: int = 0


class IndexProgressEvent(BaseModel):
    type: Literal["index_progress"] = "index_progress"
    files_done: int
    files_total: int


class IndexFinishedEvent(BaseModel):
    type: Literal["index_finished"] = "index_finished"
    files_total: int
    embedding_model: str = "off"


class IndexErrorEvent(BaseModel):
    type: Literal["index_error"] = "index_error"
    message: str


class ContextAssembledEvent(BaseModel):
    type: Literal["context_assembled"] = "context_assembled"
    step: int = 0
    total_tokens: int = 0
    available_budget: int = 0
    dropped_blocks: list[str] = Field(default_factory=list)


class ContextCompactedEvent(BaseModel):
    type: Literal["context_compacted"] = "context_compacted"
    masked_tool_results: int = 0
    deduped_files: int = 0


class SummaryUpdatedEvent(BaseModel):
    type: Literal["summary_updated"] = "summary_updated"
    version: int
    covers_through_message_id: str | None = None


class MemoryProposedEvent(BaseModel):
    type: Literal["memory_proposed"] = "memory_proposed"
    entry_id: str
    kind: str
    text: str


class MemoryUpdatedEvent(BaseModel):
    type: Literal["memory_updated"] = "memory_updated"
    entry_id: str
    status: str


class PinChangedEvent(BaseModel):
    type: Literal["pin_changed"] = "pin_changed"
    path: str
    action: Literal["pinned", "unpinned"]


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
    | TaskFinishedEvent
    | AgentStartedEvent
    | AgentFinishedEvent
    | RouteDecidedEvent
    | PlanCreatedEvent
    | PlanRevisedEvent
    | PlanApprovalRequestedEvent
    | StepStartedEvent
    | StepFinishedEvent
    | ClarificationRequestedEvent
    | ClarificationAnsweredEvent
    | UserNoteQueuedEvent
    | UserNoteDeliveredEvent
    | ProjectBriefUpdatedEvent
    | SearchStartedEvent
    | SearchResultsEvent
    | PageFetchStartedEvent
    | PageFetchFinishedEvent
    | ExtractionFinishedEvent
    | UntrustedContentFlaggedEvent
    | ResearchStartedEvent
    | ResearchNotesEvent
    | SourcesUpdatedEvent
    | BrowserSessionStartedEvent
    | BrowserFrameEvent
    | BrowserActionEvent
    | BrowserSessionClosedEvent
    | ProfileDetectedEvent
    | BaselineStartedEvent
    | BaselineFinishedEvent
    | VerificationStartedEvent
    | VerificationOutputDeltaEvent
    | VerificationFinishedEvent
    | DebugLoopStartedEvent
    | DiagnosisSubmittedEvent
    | FixAttemptStartedEvent
    | FixAttemptFinishedEvent
    | AttemptRolledBackEvent
    | IntegrityFlagRaisedEvent
    | RegressionDetectedEvent
    | FlakyTestDetectedEvent
    | ProcessStartedEvent
    | ProcessLogDeltaEvent
    | ProcessStoppedEvent
    | FailureReportCreatedEvent
    | FinalGateResultEvent
    | SelfReviewFinishedEvent
    | IndexStartedEvent
    | IndexProgressEvent
    | IndexFinishedEvent
    | IndexErrorEvent
    | ContextAssembledEvent
    | ContextCompactedEvent
    | SummaryUpdatedEvent
    | MemoryProposedEvent
    | MemoryUpdatedEvent
    | PinChangedEvent,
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
        redactor: Redactor | None = None,
        redis_client: Any | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._coalesce_s = max(0.0, coalesce_ms / 1000.0)
        self._redactor = redactor or Redactor()
        self._redis = redis_client
        self._listener_task: asyncio.Task[None] | None = None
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
        self._latest_ephemeral: dict[uuid.UUID, EventEnvelope] = {}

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
        raw_payload = event.model_dump(exclude={"type"})
        payload: dict[str, Any] = self._redactor.redact_obj(raw_payload)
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
            if self._redis is not None:
                with contextlib.suppress(Exception):
                    await self._redis.publish(
                        f"myeng:events:{task_id}",
                        envelope.model_dump_json(),
                    )
            return envelope

    def fanout_remote_envelope(self, task_id: uuid.UUID, envelope: EventEnvelope) -> None:
        """Deliver a cross-replica envelope from Redis pub/sub to local WebSocket queues."""
        for q in list(self._subscribers.get(task_id, ())):
            if not q.full():
                q.put_nowait(envelope)

    async def start_redis_listener(self) -> None:
        """Subscribe to Redis pattern `myeng:events:*` for cross-replica WebSocket fan-out."""
        redis_client = self._redis
        if redis_client is None or self._listener_task is not None:
            return

        async def _listen() -> None:
            pubsub = redis_client.pubsub()
            await pubsub.psubscribe("myeng:events:*")
            try:
                async for msg in pubsub.listen():
                    if msg.get("type") != "pmessage":
                        continue
                    channel = msg.get("channel")
                    ch_str = channel.decode("utf-8") if isinstance(channel, bytes) else str(channel)
                    tid_str = ch_str.rsplit(":", 1)[-1]
                    try:
                        tid = uuid.UUID(tid_str)
                    except ValueError:
                        continue
                    data = msg.get("data")
                    raw_json = data.decode("utf-8") if isinstance(data, bytes) else str(data)
                    with contextlib.suppress(Exception):
                        env = EventEnvelope.model_validate_json(raw_json)
                        self.fanout_remote_envelope(tid, env)
            finally:
                with contextlib.suppress(Exception):
                    await pubsub.punsubscribe("myeng:events:*")
                    await pubsub.close()

        self._listener_task = asyncio.create_task(_listen())

    async def stop_redis_listener(self) -> None:
        if self._listener_task is not None and not self._listener_task.done():
            self._listener_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._listener_task
            self._listener_task = None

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

    async def emit_ephemeral(self, task_id: uuid.UUID, event: AgentEvent) -> None:
        """Fan out a non-persisted live event (e.g. browser_frame), keeping only latest."""
        payload: dict[str, Any] = self._redactor.redact_obj(event.model_dump(exclude={"type"}))
        envelope = EventEnvelope(
            v=1,
            seq=0,
            type=event.type,
            ts=datetime.now(UTC),
            payload=payload,
        )
        self._latest_ephemeral[task_id] = envelope
        for q in list(self._subscribers.get(task_id, ())):
            if not q.full():
                q.put_nowait(envelope)

    def get_latest_ephemeral(self, task_id: uuid.UUID) -> EventEnvelope | None:
        """Return the latest ephemeral frame (e.g. browser_frame) for replay."""
        return self._latest_ephemeral.get(task_id)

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
