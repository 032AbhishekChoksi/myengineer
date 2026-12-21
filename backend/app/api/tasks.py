"""Task lifecycle, approval, event replay, change diff, and rollback endpoints."""

from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.authz.deps import authorize_project, authorize_task, require_permission
from app.authz.policy import Principal
from app.core.events import EventBus, EventEnvelope
from app.core.snapshots import rollback_to_step
from app.core.task_manager import TaskManager
from app.db.models import Approval, ApprovalStatus, Clarification, FileChange, Project, Task
from app.deps import (
    get_db_session,
    get_event_bus,
    get_model_registry,
    get_task_manager,
)
from app.errors import BadRequestError, ConflictError, NotFoundError
from app.llm.registry import ModelRegistry
from app.schemas.task import (
    ApprovalDecisionRequest,
    ApprovalResponse,
    FileChangeResponse,
    RollbackRequest,
    RollbackResponse,
    TaskCreate,
    TaskPage,
    TaskResponse,
)

router = APIRouter(tags=["tasks"])


def _to_approval_response(row: Approval) -> ApprovalResponse:
    return ApprovalResponse(
        id=row.id,
        task_id=row.task_id,
        tool_call_id=row.tool_call_id,
        tool_name=row.tool_name,
        args_json=row.args_json,
        status=row.status,
        decided_at=row.decided_at,
        reason=row.reason,
        created_at=row.created_at,
    )


def _to_task_response(
    row: Task,
    pending_approvals: list[Approval] | None = None,
    pending_clarifications: list[Clarification] | None = None,
) -> TaskResponse:
    return TaskResponse(
        id=row.id,
        project_id=row.project_id,
        goal=row.goal,
        status=row.status,
        model=row.model,
        started_at=row.started_at,
        ended_at=row.ended_at,
        step_count=row.step_count,
        input_tokens=row.input_tokens,
        output_tokens=row.output_tokens,
        cost_usd=row.cost_usd,
        final_summary=row.final_summary,
        error=row.error,
        intent=row.intent,
        state=row.state,
        plan_version=row.plan_version,
        parent_task_id=row.parent_task_id,
        route_json=row.route_json,
        created_at=row.created_at,
        pending_approvals=[_to_approval_response(a) for a in (pending_approvals or [])],
        pending_clarifications=[
            {
                "id": str(c.id),
                "task_id": str(c.task_id),
                "question": c.question,
                "options_json": c.options_json,
                "status": c.status,
            }
            for c in (pending_clarifications or [])
        ],
    )


@router.post(
    "/api/projects/{project_id}/tasks",
    response_model=TaskResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_task(
    project_id: uuid.UUID,
    payload: TaskCreate,
    principal: Principal = Depends(require_permission("tasks.create")),
    session: AsyncSession = Depends(get_db_session),
    registry: ModelRegistry = Depends(get_model_registry),
    manager: TaskManager = Depends(get_task_manager),
) -> TaskResponse:
    """Start a new autonomous agent task for a project."""
    project = await authorize_project(session, principal, project_id, "tasks.create")

    model = payload.model
    if not model:
        candidates = registry.get_role_candidates("coding")
        model = candidates[0]
    else:
        registry.resolve_model(model)

    task = await manager.start_task(
        project=project,
        goal=payload.goal,
        model=model,
        budgets=payload.budgets,
        orchestrated=payload.orchestrated,
        forced_intent=payload.forced_intent,
        parent_task_id=payload.parent_task_id,
    )
    return _to_task_response(task)


@router.get("/api/projects/{project_id}/tasks", response_model=TaskPage)
async def list_project_tasks(
    project_id: uuid.UUID,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(require_permission("tasks.list")),
    session: AsyncSession = Depends(get_db_session),
) -> TaskPage:
    """List tasks for a project, ordered newest first."""
    await authorize_project(session, principal, project_id, "tasks.list")

    total_res = await session.execute(
        select(func.count(Task.id)).where(Task.project_id == project_id)  # type: ignore[arg-type]
    )
    total = int(total_res.scalar_one() or 0)

    stmt = (
        select(Task)
        .where(Task.project_id == project_id)
        .order_by(Task.created_at.desc())  # type: ignore[attr-defined]
        .offset(offset)
        .limit(limit)
    )
    res = await session.execute(stmt)
    rows = res.scalars().all()
    return TaskPage(
        items=[_to_task_response(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/api/tasks/{task_id}", response_model=TaskResponse)
async def get_task(
    task_id: uuid.UUID,
    principal: Principal = Depends(require_permission("tasks.read")),
    session: AsyncSession = Depends(get_db_session),
) -> TaskResponse:
    """Get a task's status, stats, and any pending approvals."""
    task = await authorize_task(session, principal, task_id, "tasks.read")

    appr_res = await session.execute(
        select(Approval).where(
            Approval.task_id == task_id,
            Approval.status == ApprovalStatus.PENDING.value,
        )
    )
    pending = list(appr_res.scalars().all())
    clar_res = await session.execute(
        select(Clarification).where(
            Clarification.task_id == task_id,
            Clarification.status == "pending",
        )
    )
    pending_clars = list(clar_res.scalars().all())
    return _to_task_response(task, pending_approvals=pending, pending_clarifications=pending_clars)


@router.post("/api/tasks/{task_id}/cancel", response_model=TaskResponse)
async def cancel_task(
    task_id: uuid.UUID,
    principal: Principal = Depends(require_permission("tasks.cancel")),
    session: AsyncSession = Depends(get_db_session),
    manager: TaskManager = Depends(get_task_manager),
) -> TaskResponse:
    """Cancel a running or waiting task."""
    task = await authorize_task(session, principal, task_id, "tasks.cancel")
    await manager.cancel_task(task_id)
    await session.refresh(task)
    return _to_task_response(task)


@router.post("/api/tasks/{task_id}/approvals/{approval_id}", response_model=ApprovalResponse)
async def decide_approval(
    task_id: uuid.UUID,
    approval_id: uuid.UUID,
    payload: ApprovalDecisionRequest,
    principal: Principal = Depends(require_permission("tasks.approve")),
    session: AsyncSession = Depends(get_db_session),
    manager: TaskManager = Depends(get_task_manager),
) -> ApprovalResponse:
    """Approve or deny a pending tool call approval."""
    await authorize_task(session, principal, task_id, "tasks.approve")
    approval = await manager.resolve_approval(
        task_id=task_id,
        approval_id=approval_id,
        decision=payload.decision,
        reason=payload.reason,
    )
    return _to_approval_response(approval)


@router.get("/api/tasks/{task_id}/events", response_model=list[EventEnvelope])
async def get_task_events(
    task_id: uuid.UUID,
    after_seq: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=2000),
    principal: Principal = Depends(require_permission("tasks.read")),
    session: AsyncSession = Depends(get_db_session),
    event_bus: EventBus = Depends(get_event_bus),
) -> list[EventEnvelope]:
    """Replay persisted events for a task with seq > after_seq."""
    await authorize_task(session, principal, task_id, "tasks.read")
    return await event_bus.get_events(task_id, after_seq=after_seq, limit=limit)


@router.get("/api/tasks/{task_id}/changes", response_model=list[FileChangeResponse])
async def get_task_changes(
    task_id: uuid.UUID,
    principal: Principal = Depends(require_permission("tasks.read")),
    session: AsyncSession = Depends(get_db_session),
) -> list[FileChangeResponse]:
    """List file changes and diffs recorded during a task."""
    await authorize_task(session, principal, task_id, "tasks.read")
    stmt = (
        select(FileChange)
        .where(FileChange.task_id == task_id)
        .order_by(FileChange.step, FileChange.created_at)  # type: ignore[arg-type]
    )
    res = await session.execute(stmt)
    return [
        FileChangeResponse(
            id=row.id,
            task_id=row.task_id,
            step=row.step,
            path=row.path,
            kind=row.kind,
            diff_text=row.diff_text,
            created_at=row.created_at,
        )
        for row in res.scalars().all()
    ]


@router.post("/api/tasks/{task_id}/rollback", response_model=RollbackResponse)
async def rollback_task(
    task_id: uuid.UUID,
    payload: RollbackRequest,
    principal: Principal = Depends(require_permission("tasks.rollback")),
    session: AsyncSession = Depends(get_db_session),
    manager: TaskManager = Depends(get_task_manager),
    event_bus: EventBus = Depends(get_event_bus),
) -> RollbackResponse:
    """Reset the project workspace to a step snapshot commit (only when no task is running)."""
    task = await authorize_task(session, principal, task_id, "tasks.rollback")
    if manager.is_project_running(task.project_id):
        raise ConflictError(
            "Cannot rollback workspace while an agent task is running",
            code="task_running",
        )
    project = await session.get(Project, task.project_id)
    if project is None:
        raise NotFoundError(f"Project '{task.project_id}' not found")

    try:
        sha = await rollback_to_step(Path(project.workspace_path), payload.to_step)
    except ValueError as exc:
        raise BadRequestError(str(exc), code="snapshot_not_found") from exc

    event_bus.emit_project_event(
        project.id,
        "files_changed",
        {"task_id": str(task_id), "path": ".", "kind": "rollback"},
    )
    return RollbackResponse(task_id=task_id, to_step=payload.to_step, commit_sha=sha)
