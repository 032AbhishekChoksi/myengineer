"""Pydantic schemas for Phase 4 plans, clarifications, notes, project brief, and routing."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.agents.planner import PlanStep


class PlanStepStateResponse(BaseModel):
    """Runtime execution state for a single plan step."""

    step_id: str
    status: str
    started_at: datetime | None
    ended_at: datetime | None
    summary: str | None
    attempts: int
    tokens: int
    cost_usd: float
    error: str | None


class PlanVersionResponse(BaseModel):
    """Serialized Plan version."""

    id: uuid.UUID
    task_id: uuid.UUID
    version: int
    goal: str
    plan_json: dict[str, Any]
    created_by: str
    created_at: datetime


class TaskPlanPayload(BaseModel):
    """Response for GET /api/tasks/{id}/plan."""

    current: PlanVersionResponse | None
    step_states: list[PlanStepStateResponse] = Field(default_factory=list)
    history: list[PlanVersionResponse] = Field(default_factory=list)


class PlanEditRequest(BaseModel):
    """Request body for PUT /api/tasks/{id}/plan."""

    goal: str | None = None
    steps: list[PlanStep]
    assumptions: list[str] = Field(default_factory=list)
    tech_choices: dict[str, str] = Field(default_factory=dict)


class PlanApproveRequest(BaseModel):
    """Request body for POST /api/tasks/{id}/plan/approve."""

    approved: bool = True


class ClarificationAnswerRequest(BaseModel):
    """Request body for POST /api/tasks/{id}/clarifications/{cid}."""

    answer: str = Field(min_length=1, max_length=10000)


class ClarificationResponse(BaseModel):
    """Serialized Clarification record."""

    id: uuid.UUID
    task_id: uuid.UUID
    question: str
    options_json: list[str]
    answer: str | None
    status: str
    created_at: datetime


class UserNoteCreateRequest(BaseModel):
    """Request body for POST /api/tasks/{id}/notes."""

    content: str = Field(min_length=1, max_length=10000)


class UserNoteResponse(BaseModel):
    """Serialized UserNote record."""

    id: uuid.UUID
    task_id: uuid.UUID
    content: str
    status: str
    created_at: datetime
    delivered_at: datetime | None


class ProjectBriefResponse(BaseModel):
    """Response for GET /api/projects/{id}/brief."""

    project_id: uuid.UUID
    brief_text: str
    updated_at: datetime | None = None
    source_task_id: uuid.UUID | None = None


class ProjectSettingsUpdate(BaseModel):
    """Request body for PATCH /api/projects/{id}/settings."""

    plan_review_mode: str | None = Field(default=None, pattern="^(auto|require_approval)$")
    router_threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    browser_enabled: bool | None = None
    network_allowlist: bool | None = None
    domain_allowlist: list[str] | None = None
    domain_denylist: list[str] | None = None
