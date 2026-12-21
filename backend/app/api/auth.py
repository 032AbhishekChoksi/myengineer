"""Auth, sessions, MFA, tokens, WS tickets, members, project secrets, and admin endpoints."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.auth.rate_limit import RateLimiter
from app.auth.service import AuthService
from app.authz.deps import (
    authorize_project,
    get_current_principal,
    require_permission,
)
from app.authz.policy import Principal
from app.config import Settings
from app.db.models import (
    ApiToken,
    AuditLog,
    Organization,
    Project,
    ProjectMember,
    ProjectSecret,
    Quota,
    User,
    utcnow,
)
from app.db.models import Session as UserSession
from app.deps import get_db_session, get_settings
from app.errors import BadRequestError, NotFoundError
from app.security.keys import LocalKeyProvider, encrypt_envelope

router = APIRouter(tags=["auth"])


def _get_rate_limiter(request: Request) -> RateLimiter:
    rl = getattr(request.app.state, "rate_limiter", None)
    if rl is None:
        rl = RateLimiter()
        request.app.state.rate_limiter = rl
    return rl


class RegisterRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=1024)
    display_name: str = Field(default="", max_length=120)


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=1024)
    mfa_code: str | None = None


class TokenCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    scopes: list[str] = Field(default_factory=lambda: ["read"])
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)


class WsTicketRequest(BaseModel):
    resource_type: str
    resource_id: uuid.UUID


class ProjectMemberRequest(BaseModel):
    user_id: uuid.UUID
    role: str = Field(default="editor", pattern="^(owner|editor|viewer)$")


class ProjectSecretRequest(BaseModel):
    name: str = Field(min_length=1, max_length=128, pattern="^[A-Z0-9_]+$")
    value: str = Field(min_length=1, max_length=16384)


class QuotaUpdateRequest(BaseModel):
    scope_type: str = Field(pattern="^(org|user|project)$")
    scope_id: uuid.UUID
    monthly_cost_usd: float | None = None
    monthly_tokens: int | None = None
    max_concurrent_tasks: int | None = None
    monthly_sandbox_cpu_s: int | None = None
    max_storage_bytes: int | None = None
    monthly_browser_min: int | None = None


class KillSwitchRequest(BaseModel):
    disabled: bool


@router.post("/api/auth/register", status_code=status.HTTP_201_CREATED)
async def register(
    payload: RegisterRequest,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Register a new user when registration_mode permits."""
    rl = _get_rate_limiter(request)
    ip = request.client.host if request.client else "unknown"
    chk = await rl.check(f"register:{ip}", capacity=5, refill_per_s=0.05)
    if not chk.allowed:
        raise BadRequestError("Rate limit exceeded", code="rate_limited")
    svc = AuthService(session=session, settings=settings)
    user = await svc.register_user(
        email=payload.email, password=payload.password, display_name=payload.display_name
    )
    return {"id": str(user.id), "email": user.email, "display_name": user.display_name}


@router.post("/api/auth/login")
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Authenticate with email/password (+ optional MFA) and set HttpOnly session cookie."""
    rl = _get_rate_limiter(request)
    ip = request.client.host if request.client else "unknown"
    chk = await rl.check(f"login:{ip}", capacity=20, refill_per_s=0.2)
    if not chk.allowed:
        raise BadRequestError("Too many login attempts", code="rate_limited")

    svc = AuthService(session=session, settings=settings)
    user, sess, raw_tok, raw_csrf = await svc.authenticate_and_create_session(
        email=payload.email,
        password=payload.password,
        mfa_code=payload.mfa_code,
        ip_address=ip,
        user_agent=request.headers.get("user-agent"),
    )
    response.set_cookie(
        key=settings.session_cookie_name,
        value=raw_tok,
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="lax",
        max_age=settings.session_abs_ttl_s,
    )
    return {
        "user": {
            "id": str(user.id),
            "email": user.email,
            "display_name": user.display_name,
            "is_superadmin": user.is_superadmin,
            "mfa_enabled": user.mfa_enabled,
        },
        "session_id": str(sess.id),
        "csrf_token": raw_csrf,
    }


@router.post("/api/auth/logout")
async def logout(
    response: Response,
    principal: Principal = Depends(require_permission("sessions.manage")),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, bool]:
    """Revoke the current session and clear cookie."""
    if principal.session_id is not None:
        svc = AuthService(session=session, settings=settings)
        await svc.revoke_session(principal.session_id, principal.user_id)
    response.delete_cookie(settings.session_cookie_name)
    return {"ok": True}


@router.post("/api/auth/logout-all")
async def logout_all(
    response: Response,
    principal: Principal = Depends(require_permission("sessions.manage")),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, int]:
    """Revoke all active sessions for the current user."""
    svc = AuthService(session=session, settings=settings)
    revoked = await svc.revoke_all_sessions(principal.user_id)
    response.delete_cookie(settings.session_cookie_name)
    return {"revoked_sessions": revoked}


@router.get("/api/auth/me")
async def get_me(
    principal: Principal | None = Depends(get_current_principal),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Return current principal and deployment mode."""
    if principal is None:
        return {"authenticated": False, "app_mode": settings.app_mode, "user": None}
    return {
        "authenticated": True,
        "app_mode": settings.app_mode,
        "user": {
            "id": str(principal.user_id),
            "email": principal.email,
            "org_id": str(principal.org_id) if principal.org_id else None,
            "org_role": principal.org_role,
            "is_superadmin": principal.is_superadmin,
            "auth_method": principal.auth_method,
        },
    }


@router.get("/api/auth/sessions")
async def list_sessions(
    principal: Principal = Depends(require_permission("sessions.manage")),
    session: AsyncSession = Depends(get_db_session),
) -> list[dict[str, Any]]:
    """List active sessions for the current user."""
    rows = (
        (
            await session.execute(
                select(UserSession).where(
                    UserSession.user_id == principal.user_id,
                    UserSession.revoked_at.is_(None),  # type: ignore[union-attr]
                )
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": str(r.id),
            "ip_address": r.ip_address,
            "user_agent": r.user_agent,
            "created_at": r.created_at.isoformat(),
            "last_seen_at": r.last_seen_at.isoformat(),
            "current": r.id == principal.session_id,
        }
        for r in rows
    ]


@router.delete("/api/auth/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_session_by_id(
    session_id: uuid.UUID,
    principal: Principal = Depends(require_permission("sessions.manage")),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> None:
    """Revoke a specific session owned by the current user."""
    svc = AuthService(session=session, settings=settings)
    await svc.revoke_session(session_id, principal.user_id)


@router.post("/api/auth/mfa/setup")
async def setup_mfa(
    principal: Principal = Depends(require_permission("sessions.manage")),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Enable TOTP MFA and return secret, otpauth URI, and one-time recovery codes."""
    user = await session.get(User, principal.user_id)
    if user is None:
        raise NotFoundError("User not found")
    svc = AuthService(session=session, settings=settings)
    secret, uri, recovery = await svc.setup_mfa(user)
    return {"secret": secret, "otpauth_uri": uri, "recovery_codes": recovery}


@router.post("/api/auth/ws-ticket")
async def create_ws_ticket(
    payload: WsTicketRequest,
    principal: Principal = Depends(require_permission("ws.connect")),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, str]:
    """Issue a short-lived one-time WebSocket ticket bound to user and resource."""
    svc = AuthService(session=session, settings=settings)
    ticket = await svc.create_ws_ticket(
        user_id=principal.user_id,
        resource_type=payload.resource_type,
        resource_id=payload.resource_id,
    )
    return {"ticket": ticket}


@router.post("/api/tokens", status_code=status.HTTP_201_CREATED)
async def create_token(
    payload: TokenCreateRequest,
    principal: Principal = Depends(require_permission("tokens.manage")),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Create a scoped, prefixed API token (raw token shown once)."""
    if principal.org_id is None:
        raise BadRequestError("Principal has no organization")
    svc = AuthService(session=session, settings=settings)
    row, raw = await svc.create_api_token(
        user_id=principal.user_id,
        org_id=principal.org_id,
        name=payload.name,
        scopes=payload.scopes,
        expires_in_days=payload.expires_in_days,
    )
    return {
        "id": str(row.id),
        "name": row.name,
        "prefix": row.prefix,
        "scopes": row.scopes_json,
        "token": raw,
    }


@router.get("/api/tokens")
async def list_tokens(
    principal: Principal = Depends(require_permission("tokens.manage")),
    session: AsyncSession = Depends(get_db_session),
) -> list[dict[str, Any]]:
    """List API tokens owned by the current user."""
    rows = (
        (await session.execute(select(ApiToken).where(ApiToken.user_id == principal.user_id)))
        .scalars()
        .all()
    )
    return [
        {
            "id": str(r.id),
            "name": r.name,
            "prefix": r.prefix,
            "scopes": r.scopes_json,
            "revoked": r.revoked_at is not None,
            "last_used_at": r.last_used_at.isoformat() if r.last_used_at else None,
        }
        for r in rows
    ]


@router.delete("/api/tokens/{token_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_token(
    token_id: uuid.UUID,
    principal: Principal = Depends(require_permission("tokens.manage")),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    """Revoke an API token."""
    row = await session.get(ApiToken, token_id)
    if row is None or row.user_id != principal.user_id:
        raise NotFoundError("Token not found")
    row.revoked_at = utcnow()
    session.add(row)
    await session.commit()


@router.get("/api/projects/{project_id}/members")
async def list_project_members(
    project_id: uuid.UUID,
    principal: Principal = Depends(require_permission("projects.read")),
    session: AsyncSession = Depends(get_db_session),
) -> list[dict[str, Any]]:
    """List members of a project."""
    await authorize_project(session, principal, project_id, "projects.read")
    rows = (
        (await session.execute(select(ProjectMember).where(ProjectMember.project_id == project_id)))
        .scalars()
        .all()
    )
    return [{"id": str(r.id), "user_id": str(r.user_id), "role": r.role} for r in rows]


@router.post("/api/projects/{project_id}/members", status_code=status.HTTP_201_CREATED)
async def add_project_member(
    project_id: uuid.UUID,
    payload: ProjectMemberRequest,
    principal: Principal = Depends(require_permission("projects.members.manage")),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Add or update a project member's role."""
    await authorize_project(session, principal, project_id, "projects.members.manage")
    existing = (
        await session.execute(
            select(ProjectMember).where(
                ProjectMember.project_id == project_id,
                ProjectMember.user_id == payload.user_id,
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        existing = ProjectMember(
            project_id=project_id,
            user_id=payload.user_id,
            role=payload.role,
            created_at=utcnow(),
        )
    else:
        existing.role = payload.role
    session.add(existing)
    await session.commit()
    return {"id": str(existing.id), "user_id": str(existing.user_id), "role": existing.role}


@router.post("/api/projects/{project_id}/secrets", status_code=status.HTTP_201_CREATED)
async def set_project_secret(
    project_id: uuid.UUID,
    payload: ProjectSecretRequest,
    principal: Principal = Depends(require_permission("projects.secrets.write")),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, str]:
    """Store a write-only encrypted project secret (never returned in plaintext)."""
    await authorize_project(session, principal, project_id, "projects.secrets.write")
    kp = LocalKeyProvider.from_settings(settings)
    key_id, encrypted = encrypt_envelope(
        payload.value, kp, aad=f"project:{project_id}:{payload.name}"
    )
    existing = (
        await session.execute(
            select(ProjectSecret).where(
                ProjectSecret.project_id == project_id,
                ProjectSecret.name == payload.name,
            )
        )
    ).scalar_one_or_none()
    now = utcnow()
    if existing is None:
        existing = ProjectSecret(
            project_id=project_id,
            name=payload.name,
            encrypted_value=encrypted,
            key_id=key_id,
            created_at=now,
            updated_at=now,
        )
    else:
        existing.encrypted_value = encrypted
        existing.key_id = key_id
        existing.updated_at = now
    session.add(existing)
    await session.commit()
    return {"name": existing.name, "key_id": existing.key_id}


@router.get("/api/projects/{project_id}/secrets")
async def list_project_secrets(
    project_id: uuid.UUID,
    principal: Principal = Depends(require_permission("projects.secrets.read")),
    session: AsyncSession = Depends(get_db_session),
) -> list[dict[str, str]]:
    """List project secret names (values are write-only and never returned)."""
    await authorize_project(session, principal, project_id, "projects.secrets.read")
    rows = (
        (await session.execute(select(ProjectSecret).where(ProjectSecret.project_id == project_id)))
        .scalars()
        .all()
    )
    return [
        {"name": r.name, "key_id": r.key_id, "updated_at": r.updated_at.isoformat()} for r in rows
    ]


@router.get("/api/admin/audit")
async def query_audit_logs(
    limit: int = 100,
    principal: Principal = Depends(require_permission("admin.audit")),
    session: AsyncSession = Depends(get_db_session),
) -> list[dict[str, Any]]:
    """Admin audit log viewer."""
    _ = principal
    rows = (
        (
            await session.execute(
                select(AuditLog).order_by(AuditLog.seq.desc()).limit(min(limit, 500))  # type: ignore[attr-defined]
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": str(r.id),
            "seq": r.seq,
            "action": r.action,
            "resource_type": r.resource_type,
            "resource_id": r.resource_id,
            "outcome": r.outcome,
            "actor_id": str(r.actor_id) if r.actor_id else None,
            "created_at": r.created_at.isoformat(),
            "metadata": r.metadata_json,
        }
        for r in rows
    ]


@router.put("/api/admin/quotas")
async def set_quota(
    payload: QuotaUpdateRequest,
    principal: Principal = Depends(require_permission("admin.quotas")),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Configure resource quotas for an org, user, or project."""
    _ = principal
    row = (
        await session.execute(
            select(Quota).where(
                Quota.scope_type == payload.scope_type,
                Quota.scope_id == payload.scope_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        row = Quota(scope_type=payload.scope_type, scope_id=payload.scope_id, updated_at=utcnow())
    row.monthly_cost_usd = payload.monthly_cost_usd
    row.monthly_tokens = payload.monthly_tokens
    row.max_concurrent_tasks = payload.max_concurrent_tasks
    row.monthly_sandbox_cpu_s = payload.monthly_sandbox_cpu_s
    row.max_storage_bytes = payload.max_storage_bytes
    row.monthly_browser_min = payload.monthly_browser_min
    row.updated_at = utcnow()
    session.add(row)
    await session.commit()
    return {"id": str(row.id), "scope_type": row.scope_type, "scope_id": str(row.scope_id)}


@router.post("/api/admin/orgs/{org_id}/kill-switch")
async def toggle_org_kill_switch(
    org_id: uuid.UUID,
    payload: KillSwitchRequest,
    principal: Principal = Depends(require_permission("admin.kill_switch")),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Disable or enable an organization."""
    _ = principal
    org = await session.get(Organization, org_id)
    if org is None:
        raise NotFoundError("Organization not found")
    org.disabled = payload.disabled
    session.add(org)
    await session.commit()
    return {"org_id": str(org.id), "disabled": org.disabled}


@router.post("/api/admin/projects/{project_id}/kill-switch")
async def toggle_project_kill_switch(
    project_id: uuid.UUID,
    payload: KillSwitchRequest,
    principal: Principal = Depends(require_permission("admin.kill_switch")),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Disable or enable a project."""
    _ = principal
    proj = await session.get(Project, project_id)
    if proj is None:
        raise NotFoundError("Project not found")
    proj.disabled = payload.disabled
    session.add(proj)
    await session.commit()
    return {"project_id": str(proj.id), "disabled": proj.disabled}
