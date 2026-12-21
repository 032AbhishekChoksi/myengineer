"""Phase 9 REST API: connections, repo import, git workflows, PRs, webhooks, deploy, reports."""

from __future__ import annotations

import hashlib
import json
import uuid
from pathlib import Path
from typing import Any, Literal

import anyio
from fastapi import APIRouter, Depends, Header, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.audit.service import AuditService
from app.authz.deps import authorize_project, authorize_task, require_permission
from app.authz.policy import Principal
from app.config import Settings
from app.db.models import (
    AutomationRule,
    Connection,
    Deployment,
    GitBranchRecord,
    NotificationChannel,
    PullRequestRecord,
    RepoLink,
    Report,
    Task,
    utcnow,
)
from app.deploy.providers import FakeDeployProvider, StaticBundleDeployProvider, scan_artifact_dir
from app.deps import get_db_session, get_settings
from app.errors import BadRequestError, NotFoundError
from app.git.service import (
    generate_pr_body,
    run_pre_push_checks,
    safe_clone_repo,
    validate_branch_name,
)
from app.integrations.broker import CredentialBroker
from app.integrations.github import GitHubClient, distill_issue_to_brief
from app.integrations.webhooks import (
    MAX_WEBHOOK_PAYLOAD_BYTES,
    record_webhook_delivery,
    verify_github_signature,
)
from app.reports.generator import (
    ReportData,
    render_html_report,
    render_markdown_report,
    render_pdf_report,
)
from app.security.keys import LocalKeyProvider, encrypt_envelope

router = APIRouter(tags=["integrations"])


class ConnectionCreateRequest(BaseModel):
    provider: Literal["github", "netlify", "vercel"]
    token: str = Field(min_length=1)
    scopes: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class RepoImportRequest(BaseModel):
    connection_id: uuid.UUID | None = None
    repo_full_name: str = Field(min_length=3)
    clone_url: str = Field(min_length=10)
    default_branch: str = "main"
    depth: int = 1
    allow_submodules: bool = False


class GitBranchRequest(BaseModel):
    branch_name: str
    base_branch: str = "main"


class GitPublishRequest(BaseModel):
    branch_name: str
    verification_passed: bool = True
    unresolved_integrity_flags: int = 0
    diff_text: str = ""
    changed_files: list[str] = Field(default_factory=list)


class PrCreateRequest(BaseModel):
    connection_id: uuid.UUID
    title: str
    prose_summary: str
    head_branch: str
    base_branch: str = "main"
    draft: bool = True
    files_changed: list[str] = Field(default_factory=list)
    tests_passed: int = 0
    tests_failed: int = 0


class DeployRequest(BaseModel):
    provider: Literal["fake", "static_bundle", "netlify", "vercel"] = "fake"
    target: Literal["preview", "production"] = "preview"
    artifact_subdir: str = "."


class ReportRequest(BaseModel):
    format: Literal["markdown", "html", "pdf"] = "markdown"
    title: str = "Project Report"
    task_id: uuid.UUID | None = None


class NotificationChannelRequest(BaseModel):
    kind: Literal["in_app", "email", "webhook"]
    target: str
    secret: str | None = None
    events: list[str] = Field(default_factory=list)


class AutomationRuleRequest(BaseModel):
    label: str = "ai-fix"
    trigger_event: str = "issues.labeled"
    require_approval_for_push: bool = True
    allowed_authors: list[str] = Field(default_factory=list)


@router.post("/api/connections", status_code=status.HTTP_201_CREATED)
async def create_connection(
    payload: ConnectionCreateRequest,
    principal: Principal = Depends(require_permission("connections.write")),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Store an encrypted external integration connection (token never returned)."""
    kp = LocalKeyProvider.from_settings(settings)
    conn_id = uuid.uuid4()
    key_id, enc = encrypt_envelope(
        payload.token, kp, aad=f"connection:{conn_id}:{payload.provider}"
    )
    now = utcnow()
    row = Connection(
        id=conn_id,
        org_id=principal.org_id,
        user_id=principal.user_id,
        provider=payload.provider,
        scopes_json=payload.scopes,
        encrypted_credentials=enc,
        key_id=key_id,
        status="active",
        metadata_json=payload.metadata,
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    await session.commit()
    return {
        "id": str(row.id),
        "provider": row.provider,
        "scopes": row.scopes_json,
        "status": row.status,
    }


@router.get("/api/connections")
async def list_connections(
    principal: Principal = Depends(require_permission("connections.read")),
    session: AsyncSession = Depends(get_db_session),
) -> list[dict[str, Any]]:
    stmt = select(Connection)
    if principal.auth_method != "local" and not principal.is_superadmin:
        stmt = stmt.where(Connection.org_id == principal.org_id)
    rows = (await session.execute(stmt)).scalars().all()
    return [
        {
            "id": str(r.id),
            "provider": r.provider,
            "scopes": r.scopes_json,
            "status": r.status,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.delete("/api/connections/{connection_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_connection(
    connection_id: uuid.UUID,
    principal: Principal = Depends(require_permission("connections.write")),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    row = await session.get(Connection, connection_id)
    if row is None or (
        principal.auth_method != "local"
        and not principal.is_superadmin
        and row.org_id != principal.org_id
    ):
        raise NotFoundError("Connection not found")
    row.status = "revoked"
    row.updated_at = utcnow()
    session.add(row)
    await session.commit()


@router.post("/api/projects/{project_id}/repo/import", status_code=status.HTTP_201_CREATED)
async def import_repo(
    project_id: uuid.UUID,
    payload: RepoImportRequest,
    principal: Principal = Depends(require_permission("git.write")),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Safely clone an external repository host-side into the project's workspace."""
    project = await authorize_project(session, principal, project_id, "git.write")
    token: str | None = None
    if payload.connection_id is not None:
        kp = LocalKeyProvider.from_settings(settings)
        broker = CredentialBroker(session, kp, AuditService(session))
        async with broker.lease(
            payload.connection_id, purpose="git_clone", actor_id=principal.user_id
        ) as lease:
            token = lease.get_secret_for_host_call()
            sha = await safe_clone_repo(
                clone_url=payload.clone_url,
                dest_dir=Path(project.workspace_path),
                token=token,
                branch=payload.default_branch,
                depth=payload.depth,
                allow_submodules=payload.allow_submodules,
            )
    else:
        sha = await safe_clone_repo(
            clone_url=payload.clone_url,
            dest_dir=Path(project.workspace_path),
            branch=payload.default_branch,
            depth=payload.depth,
            allow_submodules=payload.allow_submodules,
        )

    link = RepoLink(
        project_id=project_id,
        connection_id=payload.connection_id,
        repo_full_name=payload.repo_full_name,
        default_branch=payload.default_branch,
        base_commit_sha=sha,
        clone_url=payload.clone_url,
        created_at=utcnow(),
    )
    session.add(link)
    await session.commit()
    return {
        "id": str(link.id),
        "repo_full_name": link.repo_full_name,
        "base_commit_sha": sha,
    }


@router.post("/api/projects/{project_id}/git/branch")
async def create_git_branch(
    project_id: uuid.UUID,
    payload: GitBranchRequest,
    principal: Principal = Depends(require_permission("git.write")),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    await authorize_project(session, principal, project_id, "git.write")
    valid_name = validate_branch_name(payload.branch_name)
    rec = GitBranchRecord(
        project_id=project_id,
        branch_name=valid_name,
        base_branch=payload.base_branch,
        pushed=False,
        created_at=utcnow(),
    )
    session.add(rec)
    await session.commit()
    return {"id": str(rec.id), "branch_name": rec.branch_name, "base_branch": rec.base_branch}


@router.post("/api/projects/{project_id}/git/publish")
async def pre_push_publish_check(
    project_id: uuid.UUID,
    payload: GitPublishRequest,
    principal: Principal = Depends(require_permission("git.push")),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Run code-enforced pre-push checks before pushing a branch."""
    await authorize_project(session, principal, project_id, "git.push")
    link = (
        await session.execute(select(RepoLink).where(RepoLink.project_id == project_id))
    ).scalar_one_or_none()
    default_branch = link.default_branch if link else "main"
    chk = run_pre_push_checks(
        branch_name=payload.branch_name,
        default_branch=default_branch,
        diff_text=payload.diff_text,
        changed_files=payload.changed_files,
        verification_passed=payload.verification_passed,
        unresolved_integrity_flags=payload.unresolved_integrity_flags,
    )
    if not chk.ok:
        raise BadRequestError("; ".join(chk.blocking_reasons), code="pre_push_blocked")
    return {"ok": True, "high_risk_paths": chk.high_risk_paths}


@router.post("/api/tasks/{task_id}/pr", status_code=status.HTTP_201_CREATED)
async def create_task_pr(
    task_id: uuid.UUID,
    payload: PrCreateRequest,
    principal: Principal = Depends(require_permission("git.push")),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Create a pull request from a task with DB-backed PR body."""
    task = await authorize_task(session, principal, task_id, "git.push")
    link = (
        await session.execute(select(RepoLink).where(RepoLink.project_id == task.project_id))
    ).scalar_one_or_none()
    if link is None or "/" not in link.repo_full_name:
        raise BadRequestError("Project has no linked GitHub repository")
    owner, repo = link.repo_full_name.split("/", 1)
    body = generate_pr_body(
        goal=task.goal,
        prose_summary=payload.prose_summary,
        files_changed=payload.files_changed,
        tests_passed=payload.tests_passed,
        tests_failed=payload.tests_failed,
    )
    kp = LocalKeyProvider.from_settings(settings)
    broker = CredentialBroker(session, kp, AuditService(session))
    async with broker.lease(
        payload.connection_id, purpose="create_pull_request", actor_id=principal.user_id
    ) as lease:
        gh = GitHubClient(token=lease.get_secret_for_host_call())
        pr_data = await gh.create_pull_request(
            owner,
            repo,
            title=payload.title,
            body=body,
            head=payload.head_branch,
            base=payload.base_branch,
            draft=payload.draft,
        )
    rec = PullRequestRecord(
        project_id=task.project_id,
        task_id=task.id,
        number=int(pr_data.get("number", 0)),
        url=str(pr_data.get("html_url", "")),
        title=payload.title,
        state=str(pr_data.get("state", "open")),
        head_branch=payload.head_branch,
        base_branch=payload.base_branch,
        created_at=utcnow(),
    )
    session.add(rec)
    await session.commit()
    return {"id": str(rec.id), "number": rec.number, "url": rec.url}


@router.post("/api/integrations/github/webhook")
async def github_webhook(
    request: Request,
    x_hub_signature_256: str | None = Header(default=None),
    x_github_delivery: str | None = Header(default=None),
    x_github_event: str | None = Header(default=None),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Receive GitHub webhooks with HMAC-SHA256 verification and replay protection."""
    body = await request.body()
    if len(body) > MAX_WEBHOOK_PAYLOAD_BYTES:
        raise BadRequestError("Webhook payload too large", code="payload_too_large")
    secret = getattr(request.app.state, "github_webhook_secret", "") or ""
    if not secret or not verify_github_signature(secret, body, x_hub_signature_256):
        raise BadRequestError("Invalid webhook signature", code="invalid_signature")
    if not x_github_delivery or not x_github_event:
        raise BadRequestError("Missing delivery/event headers")
    await record_webhook_delivery(session, delivery_id=x_github_delivery, event_type=x_github_event)
    payload = json.loads(body.decode("utf-8"))
    issue = payload.get("issue")
    brief = distill_issue_to_brief(issue) if isinstance(issue, dict) else None
    return {
        "accepted": True,
        "delivery_id": x_github_delivery,
        "event": x_github_event,
        "issue_brief": brief.model_dump() if brief else None,
    }


@router.post("/api/projects/{project_id}/deployments", status_code=status.HTTP_201_CREATED)
async def create_deployment(
    project_id: uuid.UUID,
    payload: DeployRequest,
    principal: Principal = Depends(require_permission("deploy.write")),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Scan build artifact and deploy to preview/production."""
    if payload.target == "production":
        # Production promotion requires admin/owner permission
        await authorize_project(session, principal, project_id, "deploy.promote")
    project = await authorize_project(session, principal, project_id, "deploy.write")

    def _resolve_and_scan() -> tuple[Path, Any]:
        ws_root = Path(project.workspace_path).resolve()
        art_dir = (ws_root / payload.artifact_subdir).resolve()
        if not art_dir.is_relative_to(ws_root):
            raise BadRequestError("Artifact path escapes workspace", code="invalid_path")
        return art_dir, scan_artifact_dir(art_dir)

    artifact_dir, scan = await anyio.to_thread.run_sync(_resolve_and_scan)
    if not scan.ok:
        raise BadRequestError("; ".join(scan.blocking_reasons), code="artifact_scan_failed")

    provider = (
        StaticBundleDeployProvider()
        if payload.provider == "static_bundle"
        else FakeDeployProvider()
    )
    res = await provider.deploy(artifact_dir, target=payload.target)
    row = Deployment(
        project_id=project_id,
        provider=payload.provider,
        target=res.target,
        url=res.url,
        status=res.status,
        artifact_hash=scan.artifact_hash,
        file_count=scan.file_count,
        size_bytes=scan.size_bytes,
        created_at=utcnow(),
    )
    session.add(row)
    await session.commit()
    return {
        "id": str(row.id),
        "url": row.url,
        "status": row.status,
        "target": row.target,
        "warnings": scan.warnings,
    }


@router.get("/api/projects/{project_id}/deployments")
async def list_deployments(
    project_id: uuid.UUID,
    principal: Principal = Depends(require_permission("deploy.read")),
    session: AsyncSession = Depends(get_db_session),
) -> list[dict[str, Any]]:
    await authorize_project(session, principal, project_id, "deploy.read")
    rows = (
        (await session.execute(select(Deployment).where(Deployment.project_id == project_id)))
        .scalars()
        .all()
    )
    return [
        {
            "id": str(r.id),
            "provider": r.provider,
            "target": r.target,
            "url": r.url,
            "status": r.status,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.post("/api/projects/{project_id}/reports")
async def generate_report(
    project_id: uuid.UUID,
    payload: ReportRequest,
    principal: Principal = Depends(require_permission("reports.create")),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Generate a deterministic Markdown, HTML, or PDF report from DB facts."""
    project = await authorize_project(session, principal, project_id, "reports.create")
    tasks = (
        (await session.execute(select(Task).where(Task.project_id == project_id))).scalars().all()
    )
    completed = sum(1 for t in tasks if t.status == "completed")
    failed = sum(1 for t in tasks if t.status == "failed")
    total_cost = sum(float(t.cost_usd) for t in tasks)

    data = ReportData(
        project_name=project.name,
        overview=project.description or "Engineering project summary",
        how_to_run="See repository README.",
        architecture="Generated from MyEngineer workspace.",
        tasks_completed=completed,
        tasks_failed=failed,
        tests_passed=0,
        tests_failed=0,
        total_cost_usd=total_cost,
    )

    if payload.format == "pdf":
        pdf_bytes = render_pdf_report(data)
        digest = hashlib.sha256(pdf_bytes).hexdigest()
        session.add(
            Report(
                project_id=project_id,
                task_id=payload.task_id,
                format="pdf",
                title=payload.title,
                content_hash=digest,
                created_at=utcnow(),
            )
        )
        await session.commit()
        return Response(content=pdf_bytes, media_type="application/pdf")

    if payload.format == "html":
        html_text = render_html_report(data)
        digest = hashlib.sha256(html_text.encode("utf-8")).hexdigest()
        session.add(
            Report(
                project_id=project_id,
                task_id=payload.task_id,
                format="html",
                title=payload.title,
                content_hash=digest,
                created_at=utcnow(),
            )
        )
        await session.commit()
        return Response(content=html_text, media_type="text/html")

    md_text = render_markdown_report(data)
    digest = hashlib.sha256(md_text.encode("utf-8")).hexdigest()
    session.add(
        Report(
            project_id=project_id,
            task_id=payload.task_id,
            format="markdown",
            title=payload.title,
            content_hash=digest,
            created_at=utcnow(),
        )
    )
    await session.commit()
    return Response(content=md_text, media_type="text/markdown")


@router.post("/api/notifications/channels", status_code=status.HTTP_201_CREATED)
async def create_notification_channel(
    payload: NotificationChannelRequest,
    principal: Principal = Depends(require_permission("notifications.write")),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    row = NotificationChannel(
        org_id=principal.org_id,
        user_id=principal.user_id,
        kind=payload.kind,
        target=payload.target,
        events_json=payload.events,
        enabled=True,
        created_at=utcnow(),
    )
    session.add(row)
    await session.commit()
    return {"id": str(row.id), "kind": row.kind, "target": row.target}


@router.post("/api/projects/{project_id}/automation", status_code=status.HTTP_201_CREATED)
async def create_automation_rule(
    project_id: uuid.UUID,
    payload: AutomationRuleRequest,
    principal: Principal = Depends(require_permission("projects.update")),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    await authorize_project(session, principal, project_id, "projects.update")
    row = AutomationRule(
        project_id=project_id,
        label=payload.label,
        trigger_event=payload.trigger_event,
        require_approval_for_push=payload.require_approval_for_push,
        allowed_authors_json=payload.allowed_authors,
        enabled=True,
        created_at=utcnow(),
    )
    session.add(row)
    await session.commit()
    return {"id": str(row.id), "label": row.label, "enabled": row.enabled}
