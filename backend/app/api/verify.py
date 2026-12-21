"""Phase 6 REST API endpoints for project profiles, manual verification, attempts, and flags."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, Literal

import yaml
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from app.authz.deps import authorize_project, require_permission
from app.authz.policy import Principal
from app.core.events import EventBus
from app.db.models import (
    Event,
    FixAttempt,
    IntegrityFlag,
    ProcessRecord,
    Project,
    Task,
    VerificationRun,
)
from app.deps import get_db_session, get_event_bus
from app.errors import BadRequestError, NotFoundError
from app.sandbox.fake_sandbox import FakeSandbox
from app.verify.profile import ProfileDetector, ProjectProfile, VerifyOverrides
from app.verify.runner import VerificationKind, VerificationRunner

router = APIRouter(
    prefix="/api",
    tags=["verification"],
    dependencies=[Depends(require_permission("verify.read"))],
)


class ManualVerifyRequest(BaseModel):
    kind: VerificationKind = "test"
    targets: list[str] = Field(default_factory=list)


class IntegrityDecisionRequest(BaseModel):
    decision: Literal["approve", "reject"]
    reason: str | None = None


@router.get("/projects/{project_id}/profile", response_model=ProjectProfile)
async def get_project_profile(
    project_id: uuid.UUID,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> ProjectProfile:
    proj = await session.get(Project, project_id)
    if proj is None:
        raise NotFoundError("Project not found", code="project_not_found")
    ws = Path(proj.workspace_path)
    return ProfileDetector().detect(ws)


@router.put("/projects/{project_id}/profile/overrides", response_model=ProjectProfile)
async def put_project_profile_overrides(
    project_id: uuid.UUID,
    body: VerifyOverrides,
    request: Request,
    principal: Principal = Depends(require_permission("verify.run")),
    session: AsyncSession = Depends(get_db_session),
) -> ProjectProfile:
    proj = await authorize_project(session, principal, project_id, "verify.run")
    ws = Path(proj.workspace_path)
    cfg_dir = ws / ".myengineer"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = cfg_dir / "verify.yaml"
    cfg_path.write_text(
        yaml.safe_dump(body.model_dump(exclude_none=True), sort_keys=False),
        encoding="utf-8",
    )
    return ProfileDetector().detect(ws)


@router.post("/projects/{project_id}/verify")
async def run_manual_verification(
    project_id: uuid.UUID,
    body: ManualVerifyRequest,
    request: Request,
    principal: Principal = Depends(require_permission("verify.run")),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    proj = await authorize_project(session, principal, project_id, "verify.run")
    if proj is None:
        raise NotFoundError("Project not found", code="project_not_found")
    ws = Path(proj.workspace_path)
    profile = ProfileDetector().detect(ws)
    specs = profile.commands.get(body.kind, [])
    if not specs:
        raise BadRequestError(
            f"No '{body.kind}' command detected in project profile.",
            code="missing_verify_command",
        )
    cmd = specs[0].command
    if body.targets:
        single_specs = profile.commands.get("test_single", [])
        if single_specs and "{target}" in single_specs[0].command:
            cmd = single_specs[0].command.format(target=" ".join(body.targets))
        else:
            cmd = f"{cmd} {' '.join(body.targets)}"

    sandbox = FakeSandbox(ws)
    runner = VerificationRunner(artifacts_dir=request.app.state.settings.data_dir / "artifacts")
    res = await runner.run(
        kind=body.kind,
        command=cmd,
        sandbox=sandbox,
        workspace_root=ws,
        task_id=uuid.uuid4(),
        timeout_s=specs[0].timeout_s,
        rerun_flaky=False,
    )
    row = VerificationRun(
        project_id=project_id,
        kind=res.kind,
        command=res.command,
        status=res.status,
        exit_code=res.exit_code,
        duration_ms=res.duration_ms,
        summary=res.summary,
        results_json={"failures": [f.model_dump() for f in res.failures]},
        raw_output_path=res.raw_output_ref,
    )
    session.add(row)
    await session.commit()
    return {"run_id": str(row.id), **res.model_dump()}


@router.get("/tasks/{task_id}/verifications")
async def list_task_verifications(
    task_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session),
) -> list[dict[str, Any]]:
    rows = (
        (
            await session.execute(
                select(VerificationRun)
                .where(VerificationRun.task_id == task_id)
                .order_by(col(VerificationRun.created_at))
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": str(r.id),
            "step_id": r.step_id,
            "kind": r.kind,
            "command": r.command,
            "status": r.status,
            "exit_code": r.exit_code,
            "duration_ms": r.duration_ms,
            "summary": r.summary,
            "failures": r.results_json.get("failures", []),
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.get("/tasks/{task_id}/verifications/{run_id}")
async def get_task_verification(
    task_id: uuid.UUID,
    run_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    row = await session.get(VerificationRun, run_id)
    if row is None or row.task_id != task_id:
        raise NotFoundError("Verification run not found", code="verification_not_found")
    return {
        "id": str(row.id),
        "kind": row.kind,
        "command": row.command,
        "status": row.status,
        "exit_code": row.exit_code,
        "duration_ms": row.duration_ms,
        "summary": row.summary,
        "failures": row.results_json.get("failures", []),
        "raw_output_path": row.raw_output_path,
        "created_at": row.created_at.isoformat(),
    }


@router.get("/tasks/{task_id}/attempts")
async def list_fix_attempts(
    task_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session),
) -> list[dict[str, Any]]:
    rows = (
        (
            await session.execute(
                select(FixAttempt)
                .where(FixAttempt.task_id == task_id)
                .order_by(col(FixAttempt.attempt_no))
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": str(r.id),
            "failure_id": r.failure_id,
            "attempt_no": r.attempt_no,
            "diagnosis": r.diagnosis_json,
            "diff_text": r.diff_text,
            "diff_hash": r.diff_hash,
            "outcome": r.outcome,
            "rolled_back": r.rolled_back,
            "commit_sha": r.commit_sha,
            "tokens": r.tokens,
            "cost_usd": r.cost_usd,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.get("/tasks/{task_id}/integrity-flags")
async def list_integrity_flags(
    task_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session),
) -> list[dict[str, Any]]:
    rows = (
        (
            await session.execute(
                select(IntegrityFlag)
                .where(IntegrityFlag.task_id == task_id)
                .order_by(col(IntegrityFlag.created_at))
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": str(r.id),
            "kind": r.kind,
            "file_path": r.file_path,
            "detail": r.detail,
            "status": r.status,
            "reason": r.reason,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.post("/tasks/{task_id}/integrity-flags/{flag_id}")
async def decide_integrity_flag(
    task_id: uuid.UUID,
    flag_id: uuid.UUID,
    body: IntegrityDecisionRequest,
    session: AsyncSession = Depends(get_db_session),
    event_bus: EventBus = Depends(get_event_bus),
) -> dict[str, Any]:
    row = await session.get(IntegrityFlag, flag_id)
    if row is None or row.task_id != task_id:
        raise NotFoundError("Integrity flag not found", code="integrity_flag_not_found")
    row.status = "approved" if body.decision == "approve" else "rejected"
    row.reason = body.reason
    session.add(row)
    await session.commit()
    return {"id": str(row.id), "status": row.status, "reason": row.reason}


@router.get("/tasks/{task_id}/failure-report")
async def get_failure_report(
    task_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    task = await session.get(Task, task_id)
    if task is None:
        raise NotFoundError("Task not found", code="task_not_found")
    rows = (
        (
            await session.execute(
                select(Event)
                .where(Event.task_id == task_id, Event.type == "failure_report_created")
                .order_by(col(Event.seq).desc())
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        return {"report": None}
    return {"report": rows[0].payload_json}


@router.get("/tasks/{task_id}/processes")
async def list_task_processes(
    task_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session),
) -> list[dict[str, Any]]:
    rows = (
        (
            await session.execute(
                select(ProcessRecord)
                .where(ProcessRecord.task_id == task_id)
                .order_by(col(ProcessRecord.started_at))
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": str(r.id),
            "name": r.name,
            "command": r.command,
            "status": r.status,
            "port": r.port,
            "exit_code": r.exit_code,
            "started_at": r.started_at.isoformat(),
        }
        for r in rows
    ]


@router.post("/tasks/{task_id}/processes/{name}/stop")
async def stop_task_process(
    task_id: uuid.UUID,
    name: str,
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    rows = (
        (
            await session.execute(
                select(ProcessRecord).where(
                    ProcessRecord.task_id == task_id, ProcessRecord.name == name
                )
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        raise NotFoundError("Process not found", code="process_not_found")
    for r in rows:
        r.status = "stopped"
        session.add(r)
    await session.commit()
    return {"name": name, "status": "stopped"}
