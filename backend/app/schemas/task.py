"""Pydantic schemas for tasks, events, approvals, file changes, and workspace files."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.agents.router import IntentType
from app.core.budget import TaskBudgets


class TaskCreate(BaseModel):
    """Request body for POST /api/projects/{id}/tasks."""

    goal: str = Field(min_length=1, max_length=20000)
    model: str | None = None
    budgets: TaskBudgets | None = None
    orchestrated: bool = False
    forced_intent: IntentType | None = None
    parent_task_id: uuid.UUID | None = None


class ApprovalResponse(BaseModel):
    """Serialized Approval record."""

    id: uuid.UUID
    task_id: uuid.UUID
    tool_call_id: str
    tool_name: str
    args_json: dict[str, Any]
    status: str
    decided_at: datetime | None
    reason: str | None
    created_at: datetime


class TaskResponse(BaseModel):
    """Serialized Task record with optional pending approvals."""

    id: uuid.UUID
    project_id: uuid.UUID
    goal: str
    status: str
    model: str
    started_at: datetime | None
    ended_at: datetime | None
    step_count: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    final_summary: str | None
    error: str | None
    intent: str | None = None
    state: str = "queued"
    plan_version: int = 0
    parent_task_id: uuid.UUID | None = None
    route_json: dict[str, Any] | None = None
    created_at: datetime
    pending_approvals: list[ApprovalResponse] = Field(default_factory=list)
    pending_clarifications: list[dict[str, Any]] = Field(default_factory=list)


class TaskPage(BaseModel):
    """Paginated list of tasks."""

    items: list[TaskResponse]
    total: int
    limit: int
    offset: int


class ApprovalDecisionRequest(BaseModel):
    """Request body for POST /api/tasks/{id}/approvals/{approval_id}."""

    decision: Literal["approve", "deny"]
    reason: str | None = Field(default=None, max_length=1000)


class FileChangeResponse(BaseModel):
    """Serialized FileChange diff record."""

    id: uuid.UUID
    task_id: uuid.UUID
    step: int
    path: str
    kind: str
    diff_text: str
    created_at: datetime


class RollbackRequest(BaseModel):
    """Request body for POST /api/tasks/{id}/rollback."""

    to_step: int = Field(ge=0)


class RollbackResponse(BaseModel):
    """Result of rolling back a project workspace to a step snapshot."""

    task_id: uuid.UUID
    to_step: int
    commit_sha: str


class FileTreeNode(BaseModel):
    """Recursive file tree node for GET /api/projects/{id}/files."""

    id: str
    name: str
    path: str
    is_dir: bool
    size: int | None = None
    children: list[FileTreeNode] | None = None


class FileContentResponse(BaseModel):
    """Response for GET /api/projects/{id}/files/content."""

    path: str
    content: str
    etag: str
    truncated: bool = False
    size_bytes: int


class FileWriteRequest(BaseModel):
    """Request body for PUT /api/projects/{id}/files/content."""

    path: str = Field(min_length=1, max_length=512)
    content: str
    if_match_etag: str = Field(min_length=1)
