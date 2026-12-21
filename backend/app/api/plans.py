"""Phase 4 endpoints for plans, clarifications, user notes, project brief, and settings."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.agents.planner import Plan, validate_plan
from app.agents.router import RouterAgent
from app.authz.deps import authorize_project, authorize_task, require_permission
from app.authz.policy import Principal
from app.core.events import EventBus, PlanRevisedEvent
from app.core.task_manager import TaskManager
from app.db.models import Plan as PlanRow
from app.db.models import (
    PlanStepState,
    ProjectBrief,
    utcnow,
)
from app.deps import get_db_session, get_event_bus, get_task_manager
from app.errors import BadRequestError, ConflictError
from app.schemas.plan import (
    ClarificationAnswerRequest,
    ClarificationResponse,
    PlanApproveRequest,
    PlanEditRequest,
    PlanStepStateResponse,
    PlanVersionResponse,
    ProjectBriefResponse,
    ProjectSettingsUpdate,
    TaskPlanPayload,
    UserNoteCreateRequest,
    UserNoteResponse,
)
from app.schemas.project import ProjectResponse

router = APIRouter(tags=["plans"])


def _to_plan_version(row: PlanRow) -> PlanVersionResponse:
    return PlanVersionResponse(
        id=row.id,
        task_id=row.task_id,
        version=row.version,
        goal=row.goal,
        plan_json=row.plan_json,
        created_by=row.created_by,
        created_at=row.created_at,
    )


@router.get("/api/tasks/{task_id}/plan", response_model=TaskPlanPayload)
async def get_task_plan(
    task_id: uuid.UUID,
    principal: Principal = Depends(require_permission("plans.read")),
    session: AsyncSession = Depends(get_db_session),
) -> TaskPlanPayload:
    """Return the current plan version, step states, and version history for a task."""
    await authorize_task(session, principal, task_id, "plans.read")

    stmt = (
        select(PlanRow).where(PlanRow.task_id == task_id).order_by(PlanRow.version.desc())  # type: ignore[attr-defined]
    )
    rows = list((await session.execute(stmt)).scalars().all())
    if not rows:
        return TaskPlanPayload(current=None, step_states=[], history=[])

    current_row = rows[0]
    st_stmt = select(PlanStepState).where(PlanStepState.plan_id == current_row.id)
    st_rows = list((await session.execute(st_stmt)).scalars().all())

    return TaskPlanPayload(
        current=_to_plan_version(current_row),
        step_states=[
            PlanStepStateResponse(
                step_id=s.step_id,
                status=s.status,
                started_at=s.started_at,
                ended_at=s.ended_at,
                summary=s.summary,
                attempts=s.attempts,
                tokens=s.tokens,
                cost_usd=s.cost_usd,
                error=s.error,
            )
            for s in st_rows
        ],
        history=[_to_plan_version(r) for r in rows],
    )


@router.put("/api/tasks/{task_id}/plan", response_model=PlanVersionResponse)
async def edit_task_plan(
    task_id: uuid.UUID,
    payload: PlanEditRequest,
    principal: Principal = Depends(require_permission("plans.edit")),
    session: AsyncSession = Depends(get_db_session),
    event_bus: EventBus = Depends(get_event_bus),
) -> PlanVersionResponse:
    """Edit the task plan while awaiting_plan_approval, creating a new validated version."""
    task = await authorize_task(session, principal, task_id, "plans.edit")
    if task.state != "awaiting_plan_approval":
        raise ConflictError(
            "Plan can only be edited while task is in 'awaiting_plan_approval' state",
            code="not_awaiting_plan_approval",
        )

    stmt = (
        select(PlanRow)
        .where(PlanRow.task_id == task_id)
        .order_by(PlanRow.version.desc())  # type: ignore[attr-defined]
        .limit(1)
    )
    latest = (await session.execute(stmt)).scalar_one_or_none()
    next_version = (latest.version + 1) if latest else 1

    plan = Plan(
        goal=payload.goal or (latest.goal if latest else task.goal),
        assumptions=payload.assumptions,
        steps=payload.steps,
        tech_choices=payload.tech_choices,
    )
    intent = task.intent or "build"
    cfg = RouterAgent().get_intent_config(intent)
    errors = validate_plan(
        plan,
        intent=intent,
        min_steps=cfg.min_plan_steps,
        max_steps=cfg.max_plan_steps,
    )
    if errors:
        raise BadRequestError("; ".join(errors), code="invalid_plan")

    new_row = PlanRow(
        task_id=task_id,
        version=next_version,
        goal=plan.goal,
        plan_json=plan.model_dump(),
        created_by="user",
    )
    session.add(new_row)
    await session.commit()
    await session.refresh(new_row)

    for s in plan.steps:
        session.add(PlanStepState(plan_id=new_row.id, step_id=s.id, status=s.status))
    task.plan_version = next_version
    session.add(task)
    await session.commit()

    await event_bus.emit(
        task_id,
        PlanRevisedEvent(
            version=next_version,
            trigger="user_edit",
            steps=[s.model_dump() for s in plan.steps],
            created_by="user",
        ),
    )
    return _to_plan_version(new_row)


@router.post("/api/tasks/{task_id}/plan/approve")
async def approve_task_plan(
    task_id: uuid.UUID,
    payload: PlanApproveRequest | None = None,
    principal: Principal = Depends(require_permission("plans.approve")),
    session: AsyncSession = Depends(get_db_session),
    manager: TaskManager = Depends(get_task_manager),
) -> dict[str, object]:
    """Approve or reject a plan awaiting user review."""
    await authorize_task(session, principal, task_id, "plans.approve")
    approved = payload.approved if payload is not None else True
    await manager.approve_plan(task_id=task_id, approved=approved)
    return {"task_id": str(task_id), "approved": approved}


@router.post(
    "/api/tasks/{task_id}/clarifications/{clarification_id}",
    response_model=ClarificationResponse,
)
async def answer_clarification(
    task_id: uuid.UUID,
    clarification_id: uuid.UUID,
    payload: ClarificationAnswerRequest,
    principal: Principal = Depends(require_permission("tasks.clarify")),
    session: AsyncSession = Depends(get_db_session),
    manager: TaskManager = Depends(get_task_manager),
) -> ClarificationResponse:
    """Submit a user answer to a pending clarification."""
    await authorize_task(session, principal, task_id, "tasks.clarify")
    row = await manager.resolve_clarification(
        task_id=task_id,
        clarification_id=clarification_id,
        answer=payload.answer,
    )
    return ClarificationResponse(
        id=row.id,
        task_id=row.task_id,
        question=row.question,
        options_json=row.options_json,
        answer=row.answer,
        status=row.status,
        created_at=row.created_at,
    )


@router.post("/api/tasks/{task_id}/notes", response_model=UserNoteResponse)
async def add_user_note(
    task_id: uuid.UUID,
    payload: UserNoteCreateRequest,
    principal: Principal = Depends(require_permission("tasks.note")),
    session: AsyncSession = Depends(get_db_session),
    manager: TaskManager = Depends(get_task_manager),
) -> UserNoteResponse:
    """Queue a mid-task user note for delivery at the next step boundary."""
    await authorize_task(session, principal, task_id, "tasks.note")
    row = await manager.queue_user_note(task_id=task_id, content=payload.content)
    return UserNoteResponse(
        id=row.id,
        task_id=row.task_id,
        content=row.content,
        status=row.status,
        created_at=row.created_at,
        delivered_at=row.delivered_at,
    )


@router.get("/api/projects/{project_id}/brief", response_model=ProjectBriefResponse)
async def get_project_brief(
    project_id: uuid.UUID,
    principal: Principal = Depends(require_permission("projects.read")),
    session: AsyncSession = Depends(get_db_session),
) -> ProjectBriefResponse:
    """Return the rolling ProjectBrief for a project."""
    await authorize_project(session, principal, project_id, "projects.read")
    brief = await session.get(ProjectBrief, project_id)
    if brief is None:
        return ProjectBriefResponse(project_id=project_id, brief_text="")
    return ProjectBriefResponse(
        project_id=brief.project_id,
        brief_text=brief.brief_text,
        updated_at=brief.updated_at,
        source_task_id=brief.source_task_id,
    )


@router.patch("/api/projects/{project_id}/settings", response_model=ProjectResponse)
async def update_project_settings(
    project_id: uuid.UUID,
    payload: ProjectSettingsUpdate,
    principal: Principal = Depends(require_permission("projects.update")),
    session: AsyncSession = Depends(get_db_session),
) -> ProjectResponse:
    """Update Phase 4/5 per-project settings in Project.settings_json."""
    project = await authorize_project(session, principal, project_id, "projects.update")
    updated_settings = dict(project.settings_json)
    for k, v in payload.model_dump(exclude_none=True).items():
        updated_settings[k] = v
    project.settings_json = updated_settings
    project.updated_at = utcnow()
    session.add(project)
    await session.commit()
    await session.refresh(project)
    return ProjectResponse(
        id=project.id,
        name=project.name,
        description=project.description,
        workspace_path=project.workspace_path,
        settings_json=project.settings_json,
        created_at=project.created_at,
        updated_at=project.updated_at,
    )
