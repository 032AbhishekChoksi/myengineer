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
    org_id: uuid.UUID | None = Field(default=None, index=True)
    worker_affinity: str | None = Field(default=None, max_length=128)
    disabled: bool = Field(default=False)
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
    key_id: str | None = Field(default=None, max_length=128)
    org_id: uuid.UUID | None = Field(default=None, index=True)
    user_id: uuid.UUID | None = Field(default=None, index=True)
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
    org_id: uuid.UUID | None = Field(default=None, index=True)
    created_by: uuid.UUID | None = Field(default=None, index=True)
    fencing_token: int = Field(default=0)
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
    resolved_by: uuid.UUID | None = Field(default=None, index=True)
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


# ---------------------------------------------------------------------------
# Phase 8: Production Hardening Models (Auth, Tenancy, Secrets, Quotas, Audit)
# ---------------------------------------------------------------------------


class Organization(SQLModel, table=True):
    """Multi-tenant organization boundary."""

    __tablename__ = "organizations"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    name: str = Field(max_length=120)
    slug: str = Field(max_length=120, unique=True, index=True)
    disabled: bool = Field(default=False)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class User(SQLModel, table=True):
    """Authenticated user account."""

    __tablename__ = "users"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    email: str = Field(max_length=255, unique=True, index=True)
    display_name: str = Field(default="", max_length=120)
    password_hash: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    is_active: bool = Field(default=True)
    is_superadmin: bool = Field(default=False)
    mfa_enabled: bool = Field(default=False)
    oidc_sub: str | None = Field(default=None, max_length=255, index=True)
    oidc_issuer: str | None = Field(default=None, max_length=255)
    failed_login_attempts: int = Field(default=0)
    locked_until: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class Membership(SQLModel, table=True):
    """User membership and role within an organization."""

    __tablename__ = "memberships"
    __table_args__ = (UniqueConstraint("org_id", "user_id", name="uq_memberships_org_user"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    org_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
        )
    )
    user_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    role: str = Field(default="member", max_length=32)  # owner | admin | member | viewer
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class ProjectMember(SQLModel, table=True):
    """Project-level role assignment."""

    __tablename__ = "project_members"
    __table_args__ = (
        UniqueConstraint("project_id", "user_id", name="uq_project_members_proj_user"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    user_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    role: str = Field(default="editor", max_length=32)  # owner | editor | viewer
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class Session(SQLModel, table=True):
    """Server-side opaque session (only token_hash stored)."""

    __tablename__ = "sessions"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    token_hash: str = Field(max_length=128, unique=True, index=True)
    csrf_token_hash: str = Field(default="", max_length=128)
    ip_address: str | None = Field(default=None, max_length=64)
    user_agent: str | None = Field(default=None, max_length=512)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    last_seen_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    expires_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False, index=True),
    )
    revoked_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )


class ApiToken(SQLModel, table=True):
    """Scoped, prefixed, revocable API bearer token."""

    __tablename__ = "api_tokens"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    org_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
        )
    )
    name: str = Field(max_length=120)
    prefix: str = Field(max_length=24, index=True)
    token_hash: str = Field(max_length=128, unique=True, index=True)
    scopes_json: list[str] = Field(
        default_factory=lambda: ["read"],
        sa_column=Column(JSON, nullable=False, default=list),
    )
    expires_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    last_used_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    revoked_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class MfaCredential(SQLModel, table=True):
    """TOTP secret (encrypted) and hashed recovery codes per user."""

    __tablename__ = "mfa_credentials"

    user_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    )
    secret_encrypted: str = Field(sa_column=Column(Text, nullable=False))
    recovery_codes_json: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSON, nullable=False, default=list),
    )
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class WsTicket(SQLModel, table=True):
    """Short-lived one-time WebSocket authentication ticket."""

    __tablename__ = "ws_tickets"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    token_hash: str = Field(max_length=128, unique=True, index=True)
    resource_type: str = Field(max_length=32)  # task | project
    resource_id: uuid.UUID = Field(index=True)
    expires_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    used_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class Invite(SQLModel, table=True):
    """Organization or project invitation."""

    __tablename__ = "invites"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    org_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
        )
    )
    project_id: uuid.UUID | None = Field(
        default=None,
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True),
    )
    email: str = Field(max_length=255, index=True)
    role: str = Field(default="member", max_length=32)
    token_hash: str = Field(max_length=128, unique=True, index=True)
    invited_by: uuid.UUID = Field(index=True)
    expires_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    accepted_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    revoked_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class AuditLog(SQLModel, table=True):
    """Append-only, hash-chained, redacted security and governance audit log."""

    __tablename__ = "audit_logs"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    seq: int = Field(default=0, index=True)
    org_id: uuid.UUID | None = Field(default=None, index=True)
    actor_id: uuid.UUID | None = Field(default=None, index=True)
    actor_type: str = Field(default="user", max_length=32)  # user | token | system | worker
    action: str = Field(max_length=128, index=True)
    resource_type: str = Field(max_length=64, index=True)
    resource_id: str | None = Field(default=None, max_length=128, index=True)
    outcome: str = Field(default="allow", max_length=32, index=True)  # allow | deny | error
    ip_address: str | None = Field(default=None, max_length=64)
    user_agent: str | None = Field(default=None, max_length=512)
    request_id: str | None = Field(default=None, max_length=64)
    metadata_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSON, nullable=False, default=dict),
    )
    prev_hash: str = Field(default="", max_length=128)
    entry_hash: str = Field(default="", max_length=128, index=True)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False, index=True),
    )


class Quota(SQLModel, table=True):
    """Configured resource quotas for org, user, or project."""

    __tablename__ = "quotas"
    __table_args__ = (UniqueConstraint("scope_type", "scope_id", name="uq_quotas_scope"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    scope_type: str = Field(max_length=32, index=True)  # org | user | project
    scope_id: uuid.UUID = Field(index=True)
    monthly_cost_usd: float | None = Field(default=None)
    monthly_tokens: int | None = Field(default=None)
    max_concurrent_tasks: int | None = Field(default=None)
    monthly_sandbox_cpu_s: int | None = Field(default=None)
    max_storage_bytes: int | None = Field(default=None)
    monthly_browser_min: int | None = Field(default=None)
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class QuotaUsage(SQLModel, table=True):
    """Monthly accumulated resource usage per scope."""

    __tablename__ = "quota_usages"
    __table_args__ = (
        UniqueConstraint("scope_type", "scope_id", "period_ym", name="uq_quota_usage_period"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    scope_type: str = Field(max_length=32, index=True)
    scope_id: uuid.UUID = Field(index=True)
    period_ym: str = Field(max_length=7, index=True)  # YYYY-MM
    cost_usd: float = Field(default=0.0)
    tokens: int = Field(default=0)
    sandbox_cpu_s: int = Field(default=0)
    storage_bytes: int = Field(default=0)
    browser_min: int = Field(default=0)
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class KeyRecord(SQLModel, table=True):
    """Key-encryption-key metadata for envelope encryption and rotation."""

    __tablename__ = "key_records"

    key_id: str = Field(max_length=128, primary_key=True)
    provider: str = Field(max_length=64)
    status: str = Field(default="active", max_length=32)  # active | retired
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    retired_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )


class ProjectSecret(SQLModel, table=True):
    """User-supplied encrypted environment variable for project sandbox commands."""

    __tablename__ = "project_secrets"
    __table_args__ = (UniqueConstraint("project_id", "name", name="uq_project_secrets_name"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    name: str = Field(max_length=128)
    encrypted_value: str = Field(sa_column=Column(Text, nullable=False))
    key_id: str = Field(max_length=128)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class WorkerLease(SQLModel, table=True):
    """Distributed worker lease with fencing token for task execution."""

    __tablename__ = "worker_leases"

    task_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True)
    )
    worker_id: str = Field(max_length=128, index=True)
    fencing_token: int = Field(default=1)
    acquired_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    heartbeat_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    expires_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False, index=True),
    )


class IdempotencyKey(SQLModel, table=True):
    """Idempotency cache for non-idempotent POST requests."""

    __tablename__ = "idempotency_keys"
    __table_args__ = (UniqueConstraint("scope_key", "key", name="uq_idempotency_scope_key"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    scope_key: str = Field(max_length=128, index=True)
    key: str = Field(max_length=128)
    request_hash: str = Field(max_length=128)
    response_status: int = Field(default=200)
    response_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSON, nullable=False, default=dict),
    )
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    expires_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False, index=True),
    )


# ---------------------------------------------------------------------------
# Phase 9: Integrations, Git, Deployments, Reports, Notifications
# ---------------------------------------------------------------------------


class Connection(SQLModel, table=True):
    """Encrypted external provider connection (GitHub, Netlify, Vercel)."""

    __tablename__ = "connections"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    org_id: uuid.UUID | None = Field(default=None, index=True)
    user_id: uuid.UUID | None = Field(default=None, index=True)
    provider: str = Field(max_length=64, index=True)
    scopes_json: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSON, nullable=False, default=list),
    )
    encrypted_credentials: str = Field(sa_column=Column(Text, nullable=False))
    key_id: str = Field(max_length=128)
    status: str = Field(default="active", max_length=32)  # active | revoked | expired
    expires_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    metadata_json: dict[str, Any] = Field(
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


class RepoLink(SQLModel, table=True):
    """Links a project workspace to an imported GitHub repository."""

    __tablename__ = "repo_links"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    connection_id: uuid.UUID | None = Field(default=None)
    repo_full_name: str = Field(max_length=255)
    default_branch: str = Field(default="main", max_length=128)
    base_commit_sha: str = Field(default="", max_length=64)
    clone_url: str = Field(max_length=512)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class GitBranchRecord(SQLModel, table=True):
    """Tracks agent-created git branches."""

    __tablename__ = "git_branch_records"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    task_id: uuid.UUID | None = Field(default=None)
    branch_name: str = Field(max_length=255)
    base_branch: str = Field(max_length=128)
    pushed: bool = Field(default=False)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class PullRequestRecord(SQLModel, table=True):
    """Tracks pull requests opened from tasks."""

    __tablename__ = "pull_request_records"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    task_id: uuid.UUID | None = Field(default=None)
    number: int = Field(default=0)
    url: str = Field(max_length=512)
    title: str = Field(max_length=255)
    state: str = Field(default="open", max_length=32)
    head_branch: str = Field(max_length=255)
    base_branch: str = Field(max_length=128)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class Deployment(SQLModel, table=True):
    """Deployment record (preview/production) for a project."""

    __tablename__ = "deployments"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    provider: str = Field(max_length=64)
    target: str = Field(default="preview", max_length=32)
    url: str = Field(default="", max_length=512)
    status: str = Field(default="pending", max_length=32)
    artifact_hash: str = Field(default="", max_length=128)
    file_count: int = Field(default=0)
    size_bytes: int = Field(default=0)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class Report(SQLModel, table=True):
    """Generated project/task report metadata."""

    __tablename__ = "reports"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    task_id: uuid.UUID | None = Field(default=None)
    format: str = Field(max_length=16)
    title: str = Field(max_length=255)
    content_hash: str = Field(max_length=128)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class NotificationChannel(SQLModel, table=True):
    """Configured notification channel (in_app, email, webhook)."""

    __tablename__ = "notification_channels"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    org_id: uuid.UUID | None = Field(default=None, index=True)
    user_id: uuid.UUID | None = Field(default=None, index=True)
    kind: str = Field(max_length=32)
    target: str = Field(max_length=512)
    secret_encrypted: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    events_json: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSON, nullable=False, default=list),
    )
    enabled: bool = Field(default=True)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class NotificationDelivery(SQLModel, table=True):
    """Outbound notification delivery attempt and dead-letter state."""

    __tablename__ = "notification_deliveries"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    channel_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("notification_channels.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    event_type: str = Field(max_length=64)
    payload_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSON, nullable=False, default=dict),
    )
    status: str = Field(default="pending", max_length=32)
    attempts: int = Field(default=0)
    last_error: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class InboundWebhookDelivery(SQLModel, table=True):
    """Replay protection record for inbound GitHub webhooks."""

    __tablename__ = "inbound_webhook_deliveries"

    delivery_id: str = Field(max_length=128, primary_key=True)
    provider: str = Field(max_length=64)
    event_type: str = Field(max_length=64)
    received_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class AutomationRule(SQLModel, table=True):
    """Opt-in label-triggered issue automation rule."""

    __tablename__ = "automation_rules"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    label: str = Field(max_length=64)
    trigger_event: str = Field(default="issues.labeled", max_length=64)
    require_approval_for_push: bool = Field(default=True)
    allowed_authors_json: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSON, nullable=False, default=list),
    )
    enabled: bool = Field(default=True)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
