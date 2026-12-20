"""SQLModel database models."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import JSON, Column, DateTime, ForeignKey, Index, Text, UniqueConstraint
from sqlmodel import Field, SQLModel


def utcnow() -> datetime:
    """Return the current UTC timestamp."""
    return datetime.now(UTC)


class MessageRole(StrEnum):
    """Allowed roles for persisted chat messages."""

    USER = "user"
    ASSISTANT = "assistant"
    SYSTEM = "system"


class TaskStatus(StrEnum):
    """Lifecycle states for an agent task."""

    QUEUED = "queued"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    COMPLETED = "completed"
    COMPLETED_WITH_ISSUES = "completed_with_issues"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"


class ApprovalStatus(StrEnum):
    """Decision states for a tool approval request."""

    PENDING = "pending"
    APPROVED = "approved"
    DENIED = "denied"
    EXPIRED = "expired"


class FileChangeKind(StrEnum):
    """File mutation types recorded during a task."""

    CREATE = "create"
    MODIFY = "modify"
    DELETE = "delete"


class Project(SQLModel, table=True):
    """A software engineering project with an isolated workspace directory."""

    __tablename__ = "projects"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    name: str = Field(max_length=120, unique=True, index=True)
    description: str = Field(default="", max_length=2000)
    workspace_path: str = Field(max_length=512)
    settings_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSON, nullable=False, default=dict),
    )
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class Message(SQLModel, table=True):
    """A persisted message within a project's conversation."""

    __tablename__ = "messages"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    role: str = Field(max_length=32)
    content: str = Field(sa_column=Column(Text, nullable=False))
    model: str | None = Field(default=None, max_length=128)
    is_partial: bool = Field(default=False)
    input_tokens: int | None = Field(default=None)
    output_tokens: int | None = Field(default=None)
    cost_usd: float | None = Field(default=None)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False, index=True),
    )


class ProviderCredential(SQLModel, table=True):
    """Encrypted API key and optional base URL for an LLM provider."""

    __tablename__ = "provider_credentials"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    provider: str = Field(max_length=64, unique=True, index=True)
    encrypted_key: str = Field(sa_column=Column(Text, nullable=False))
    base_url: str | None = Field(default=None, max_length=512)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class LLMUsage(SQLModel, table=True):
    """Recorded LLM call usage, cost, latency, and status."""

    __tablename__ = "llm_usage"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    project_id: uuid.UUID | None = Field(
        default=None,
        sa_column=Column(
            ForeignKey("projects.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    provider: str = Field(max_length=64, index=True)
    model: str = Field(max_length=128, index=True)
    input_tokens: int = Field(default=0)
    output_tokens: int = Field(default=0)
    cost_usd: float = Field(default=0.0)
    latency_ms: int = Field(default=0)
    status: str = Field(max_length=32, index=True)
    estimated: bool = Field(default=False)
    error_code: str | None = Field(default=None, max_length=64)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False, index=True),
    )


class AppSetting(SQLModel, table=True):
    """Key-value JSON settings persisted in the database (e.g. model roles)."""

    __tablename__ = "app_settings"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    key: str = Field(max_length=128, unique=True, index=True)
    value_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSON, nullable=False, default=dict),
    )
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class Task(SQLModel, table=True):
    """An autonomous agent task executed within a project's workspace."""

    __tablename__ = "tasks"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    goal: str = Field(sa_column=Column(Text, nullable=False))
    status: str = Field(default=TaskStatus.QUEUED, max_length=32, index=True)
    model: str = Field(max_length=128)
    started_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    ended_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    step_count: int = Field(default=0)
    input_tokens: int = Field(default=0)
    output_tokens: int = Field(default=0)
    cost_usd: float = Field(default=0.0)
    final_summary: str | None = Field(
        default=None,
        sa_column=Column(Text, nullable=True),
    )
    error: str | None = Field(
        default=None,
        sa_column=Column(Text, nullable=True),
    )
    intent: str | None = Field(default=None, max_length=32)
    route_json: dict[str, Any] | None = Field(
        default=None,
        sa_column=Column(JSON, nullable=True),
    )
    parent_task_id: uuid.UUID | None = Field(
        default=None,
        sa_column=Column(
            ForeignKey("tasks.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    plan_version: int = Field(default=0)
    state: str = Field(default="queued", max_length=32, index=True)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False, index=True),
    )


class Event(SQLModel, table=True):
    """Persisted ordered event for a task (source of truth for replay)."""

    __tablename__ = "events"
    __table_args__ = (
        UniqueConstraint("task_id", "seq", name="uq_events_task_seq"),
        Index("ix_events_task_seq", "task_id", "seq"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    task_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tasks.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    seq: int = Field(nullable=False)
    type: str = Field(max_length=64, index=True)
    payload_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSON, nullable=False, default=dict),
    )
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class FileChange(SQLModel, table=True):
    """Persisted file diff produced by the agent during a task step."""

    __tablename__ = "file_changes"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    task_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tasks.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    step: int = Field(default=0)
    path: str = Field(max_length=512)
    kind: str = Field(max_length=16)
    diff_text: str = Field(default="", sa_column=Column(Text, nullable=False))
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class Approval(SQLModel, table=True):
    """Persisted user approval request for a dangerous tool call."""

    __tablename__ = "approvals"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    task_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tasks.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    tool_call_id: str = Field(max_length=128)
    tool_name: str = Field(max_length=64)
    args_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSON, nullable=False, default=dict),
    )
    status: str = Field(default=ApprovalStatus.PENDING, max_length=32, index=True)
    decided_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    reason: str | None = Field(
        default=None,
        sa_column=Column(Text, nullable=True),
    )
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class Plan(SQLModel, table=True):
    """Immutable versioned execution plan for a task."""

    __tablename__ = "plans"
    __table_args__ = (UniqueConstraint("task_id", "version", name="uq_plans_task_version"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    task_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tasks.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    version: int = Field(default=1)
    goal: str = Field(sa_column=Column(Text, nullable=False))
    plan_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSON, nullable=False, default=dict),
    )
    created_by: str = Field(default="planner", max_length=32)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class PlanStepState(SQLModel, table=True):
    """Persisted runtime execution state for each step in a Plan version."""

    __tablename__ = "plan_step_states"
    __table_args__ = (UniqueConstraint("plan_id", "step_id", name="uq_step_state_plan_step"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    plan_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("plans.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    step_id: str = Field(max_length=64)
    status: str = Field(default="pending", max_length=32)
    started_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    ended_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    summary: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    attempts: int = Field(default=0)
    tokens: int = Field(default=0)
    cost_usd: float = Field(default=0.0)
    error: str | None = Field(default=None, sa_column=Column(Text, nullable=True))


class ProjectBrief(SQLModel, table=True):
    """Rolling project memory summarizing stack, commands, and key decisions."""

    __tablename__ = "project_briefs"

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            primary_key=True,
        )
    )
    brief_text: str = Field(default="", sa_column=Column(Text, nullable=False))
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    source_task_id: uuid.UUID | None = Field(
        default=None,
        sa_column=Column(
            ForeignKey("tasks.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )


class UserNote(SQLModel, table=True):
    """Mid-task note queued by the user and delivered at the next step boundary."""

    __tablename__ = "user_notes"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    task_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tasks.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    content: str = Field(sa_column=Column(Text, nullable=False))
    status: str = Field(default="pending", max_length=32, index=True)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    delivered_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )


class Clarification(SQLModel, table=True):
    """Persisted clarification question paused for user input."""

    __tablename__ = "clarifications"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    task_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tasks.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    question: str = Field(sa_column=Column(Text, nullable=False))
    options_json: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSON, nullable=False, default=list),
    )
    answer: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    status: str = Field(default="pending", max_length=32, index=True)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class Source(SQLModel, table=True):
    """Persisted web/PDF source metadata for a task."""

    __tablename__ = "sources"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    task_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tasks.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    url: str = Field(max_length=2048)
    canonical_url: str = Field(max_length=2048)
    title: str = Field(default="", max_length=512)
    domain: str = Field(default="", max_length=255, index=True)
    fetched_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    content_hash: str = Field(default="", max_length=128)
    status: int = Field(default=200)
    quality_score: float = Field(default=0.0)
    flags_json: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSON, nullable=False, default=list),
    )
    extraction_method: str = Field(default="static", max_length=16)
    chunk_count: int = Field(default=0)


class SourceChunk(SQLModel, table=True):
    """Paginated Markdown chunk of a fetched Source (subject to retention TTL)."""

    __tablename__ = "source_chunks"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    source_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("sources.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    idx: int = Field(default=0)
    text: str = Field(sa_column=Column(Text, nullable=False))
    token_count: int = Field(default=0)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False, index=True),
    )


class ResearchNote(SQLModel, table=True):
    """Synthesized research findings produced by Researcher for a task."""

    __tablename__ = "research_notes"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    task_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tasks.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    step_id: str | None = Field(default=None, max_length=64)
    question: str = Field(sa_column=Column(Text, nullable=False))
    notes_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSON, nullable=False, default=dict),
    )
    confidence: float = Field(default=0.0)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class Citation(SQLModel, table=True):
    """Validated citation linking a ResearchNote to a Source and <=300-char excerpt."""

    __tablename__ = "citations"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    note_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("research_notes.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    source_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("sources.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    chunk_idx: int = Field(default=0)
    excerpt: str = Field(default="", max_length=300)


class SearchLog(SQLModel, table=True):
    """Audit/cost log of executed web searches."""

    __tablename__ = "search_logs"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    task_id: uuid.UUID | None = Field(
        default=None,
        sa_column=Column(
            ForeignKey("tasks.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    query: str = Field(max_length=512)
    provider: str = Field(max_length=64)
    result_count: int = Field(default=0)
    latency_ms: int = Field(default=0)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False, index=True),
    )


class SearchCache(SQLModel, table=True):
    """TTL cache of normalized search results."""

    __tablename__ = "search_cache"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    cache_key: str = Field(max_length=128, unique=True, index=True)
    provider: str = Field(max_length=64)
    results_json: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSON, nullable=False, default=list),
    )
    expires_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False, index=True),
    )


class PageCache(SQLModel, table=True):
    """TTL cache of fetched page metadata/content."""

    __tablename__ = "page_cache"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    canonical_url: str = Field(max_length=2048, index=True)
    content_hash: str = Field(max_length=128)
    content_type: str = Field(max_length=128)
    text_body: str = Field(default="", sa_column=Column(Text, nullable=False))
    expires_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False, index=True),
    )


# --- Phase 6 Models ---


class VerificationRun(SQLModel, table=True):
    """Persisted result of a test, lint, typecheck, build, or run verification."""

    __tablename__ = "verification_runs"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    task_id: uuid.UUID | None = Field(
        default=None,
        sa_column=Column(ForeignKey("tasks.id", ondelete="CASCADE"), nullable=True, index=True),
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
    )
    step_id: str | None = Field(default=None, max_length=64)
    kind: str = Field(max_length=32)
    command: str = Field(max_length=1024)
    status: str = Field(max_length=32)
    exit_code: int | None = Field(default=None)
    duration_ms: int = Field(default=0)
    summary: str = Field(default="", max_length=512)
    results_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSON, nullable=False, default=dict),
    )
    raw_output_path: str = Field(default="", max_length=1024)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class Baseline(SQLModel, table=True):
    """Pre-edit verification baseline captured for a task."""

    __tablename__ = "baselines"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    task_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True),
    )
    commit_sha: str | None = Field(default=None, max_length=64)
    verification_run_id: uuid.UUID | None = Field(
        default=None,
        sa_column=Column(ForeignKey("verification_runs.id", ondelete="SET NULL"), nullable=True),
    )
    partial: bool = Field(default=False)
    notes: str = Field(default="", sa_column=Column(Text, nullable=False, default=""))
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class FixAttempt(SQLModel, table=True):
    """Single diagnosis + patch + verification attempt in the debug loop."""

    __tablename__ = "fix_attempts"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    task_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True),
    )
    step_id: str | None = Field(default=None, max_length=64)
    failure_id: str = Field(max_length=64, index=True)
    attempt_no: int = Field(default=1)
    diagnosis_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSON, nullable=False, default=dict),
    )
    diff_text: str = Field(default="", sa_column=Column(Text, nullable=False, default=""))
    diff_hash: str = Field(default="", max_length=64)
    outcome: str = Field(default="no_change", max_length=32)
    verification_run_id: uuid.UUID | None = Field(
        default=None,
        sa_column=Column(ForeignKey("verification_runs.id", ondelete="SET NULL"), nullable=True),
    )
    commit_sha: str | None = Field(default=None, max_length=64)
    rolled_back: bool = Field(default=False)
    tokens: int = Field(default=0)
    cost_usd: float = Field(default=0.0)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class IntegrityFlag(SQLModel, table=True):
    """Suspicious diff pattern requiring human review (tampering/suppression)."""

    __tablename__ = "integrity_flags"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    task_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True),
    )
    attempt_id: uuid.UUID | None = Field(
        default=None,
        sa_column=Column(ForeignKey("fix_attempts.id", ondelete="SET NULL"), nullable=True),
    )
    kind: str = Field(max_length=32)
    file_path: str = Field(default="", max_length=512)
    detail: str = Field(default="", sa_column=Column(Text, nullable=False, default=""))
    status: str = Field(default="flagged", max_length=32)
    reason: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class ProcessRecord(SQLModel, table=True):
    """Background process started inside the sandbox for server/app verification."""

    __tablename__ = "process_records"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    task_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True),
    )
    name: str = Field(max_length=128)
    command: str = Field(max_length=1024)
    status: str = Field(default="running", max_length=32)
    port: int | None = Field(default=None)
    started_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    ended_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    exit_code: int | None = Field(default=None)
    log_path: str = Field(default="", max_length=1024)


# --- Phase 7 Models ---


class IndexJob(SQLModel, table=True):
    """Tracks background or manual code-indexing runs for a project."""

    __tablename__ = "index_jobs"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
    )
    kind: str = Field(default="incremental", max_length=32)
    status: str = Field(default="queued", max_length=32)
    progress: float = Field(default=0.0)
    error: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    started_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    ended_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )


class ContextSnapshot(SQLModel, table=True):
    """Per-step context assembly report persisted when inspector/logging is enabled."""

    __tablename__ = "context_snapshots"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    task_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True),
    )
    step: int = Field(default=0)
    llm_call_id: str = Field(default="", max_length=64)
    report_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSON, nullable=False, default=dict),
    )
    blocks_ref: str = Field(default="", max_length=1024)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class ConversationSummary(SQLModel, table=True):
    """Versioned rolling summary of older conversation turns for a task."""

    __tablename__ = "conversation_summaries"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    task_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True),
    )
    version: int = Field(default=1)
    text: str = Field(default="", sa_column=Column(Text, nullable=False, default=""))
    covers_through_message_id: str | None = Field(default=None, max_length=64)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class MemoryEntry(SQLModel, table=True):
    """Structured ProjectMemory v2 entry with provenance, confidence, and review status."""

    __tablename__ = "memory_entries"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
    )
    kind: str = Field(max_length=32)
    text: str = Field(sa_column=Column(Text, nullable=False))
    provenance_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSON, nullable=False, default=dict),
    )
    confidence: float = Field(default=0.8)
    status: str = Field(default="active", max_length=32)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class Pin(SQLModel, table=True):
    """User- or agent-pinned file span kept in prompt context."""

    __tablename__ = "pins"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
    )
    task_id: uuid.UUID | None = Field(
        default=None,
        sa_column=Column(ForeignKey("tasks.id", ondelete="CASCADE"), nullable=True, index=True),
    )
    path: str = Field(max_length=512)
    start_line: int | None = Field(default=None)
    end_line: int | None = Field(default=None)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
