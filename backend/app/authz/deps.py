"""FastAPI authorization dependencies, CSRF verification, and WebSocket ticket auth."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Coroutine
from datetime import UTC, datetime
from typing import Any

from fastapi import Depends, Request, WebSocket, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.auth.tokens import constant_time_compare, hash_token
from app.authz.policy import Principal, Resource, can
from app.config import Settings
from app.db.models import (
    ApiToken,
    Membership,
    Organization,
    Project,
    ProjectMember,
    Task,
    User,
    WsTicket,
    utcnow,
)
from app.db.models import Session as UserSession
from app.deps import get_db_session, get_settings
from app.errors import AppError, NotFoundError

LOCAL_USER_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")
LOCAL_ORG_ID = uuid.UUID("00000000-0000-0000-0000-000000000002")

_UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


class UnauthorizedError(AppError):
    """Raised when authentication is missing or invalid."""

    def __init__(
        self, message: str = "Authentication required", code: str = "unauthorized"
    ) -> None:
        super().__init__(code=code, message=message, status_code=status.HTTP_401_UNAUTHORIZED)


class ForbiddenError(AppError):
    """Raised when an authenticated principal lacks permission."""

    def __init__(self, message: str = "Forbidden", code: str = "forbidden") -> None:
        super().__init__(code=code, message=message, status_code=status.HTTP_403_FORBIDDEN)


def local_principal() -> Principal:
    """Return the implicit local-mode principal."""
    return Principal(
        user_id=LOCAL_USER_ID,
        org_id=LOCAL_ORG_ID,
        org_role="owner",
        is_superadmin=True,
        scopes=frozenset({"read", "write", "admin"}),
        auth_method="local",
        email="local@myengineer.local",
    )


def _as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


async def _principal_for_user(
    session: AsyncSession,
    user: User,
    *,
    auth_method: str,
    scopes: frozenset[str],
    session_id: uuid.UUID | None = None,
    org_id_override: uuid.UUID | None = None,
) -> Principal:
    stmt = select(Membership).where(Membership.user_id == user.id)
    if org_id_override is not None:
        stmt = stmt.where(Membership.org_id == org_id_override)
    membership = (await session.execute(stmt)).scalars().first()
    return Principal(
        user_id=user.id,
        org_id=membership.org_id if membership else org_id_override,
        org_role=membership.role if membership else "viewer",
        is_superadmin=user.is_superadmin,
        scopes=scopes,
        auth_method=auth_method,  # type: ignore[arg-type]
        session_id=session_id,
        email=user.email,
    )


async def get_current_principal(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> Principal | None:
    """Resolve the current Principal from Bearer token, session cookie, or local mode."""
    auth_header = request.headers.get("Authorization", "").strip()
    if auth_header.lower().startswith("bearer "):
        raw_token = auth_header[7:].strip()
        if not raw_token:
            raise UnauthorizedError("Empty bearer token")
        token_hash = hash_token(raw_token)
        row = (
            await session.execute(select(ApiToken).where(ApiToken.token_hash == token_hash))
        ).scalar_one_or_none()
        now = utcnow()
        if (
            row is None
            or row.revoked_at is not None
            or (row.expires_at is not None and _as_utc(row.expires_at) <= now)
        ):
            raise UnauthorizedError("Invalid or expired API token")
        user = await session.get(User, row.user_id)
        if user is None or not user.is_active:
            raise UnauthorizedError("User account disabled")
        row.last_used_at = now
        session.add(row)
        await session.commit()
        return await _principal_for_user(
            session,
            user,
            auth_method="token",
            scopes=frozenset(str(s) for s in row.scopes_json),
            org_id_override=row.org_id,
        )

    cookie_val = request.cookies.get(settings.session_cookie_name)
    if cookie_val:
        token_hash = hash_token(cookie_val)
        sess = (
            await session.execute(select(UserSession).where(UserSession.token_hash == token_hash))
        ).scalar_one_or_none()
        now = utcnow()
        if sess is None or sess.revoked_at is not None or _as_utc(sess.expires_at) <= now:
            raise UnauthorizedError("Invalid or expired session")
        idle_elapsed = (now - _as_utc(sess.last_seen_at)).total_seconds()
        if idle_elapsed > settings.session_idle_ttl_s:
            sess.revoked_at = now
            session.add(sess)
            await session.commit()
            raise UnauthorizedError("Session timed out due to inactivity")

        # Verify CSRF for unsafe cookie-authenticated requests
        if request.method.upper() in _UNSAFE_METHODS:
            _verify_csrf_headers(request, sess, settings)

        user = await session.get(User, sess.user_id)
        if user is None or not user.is_active:
            raise UnauthorizedError("User account disabled")
        sess.last_seen_at = now
        session.add(sess)
        await session.commit()
        return await _principal_for_user(
            session,
            user,
            auth_method="session",
            scopes=frozenset({"read", "write", "admin"}),
            session_id=sess.id,
        )

    if settings.app_mode == "local":
        return local_principal()

    return None


def _verify_csrf_headers(request: Request, sess: UserSession, settings: Settings) -> None:
    """Enforce Origin/Sec-Fetch-Site and double-submit CSRF token for cookie sessions."""
    sec_fetch_site = request.headers.get("Sec-Fetch-Site", "").lower()
    if sec_fetch_site and sec_fetch_site not in {"same-origin", "same-site", "none"}:
        raise ForbiddenError("Cross-site request blocked by Sec-Fetch-Site", code="csrf_failed")

    origin = request.headers.get("Origin")
    if origin and "*" not in settings.cors_origins and origin not in settings.cors_origins:
        raise ForbiddenError("Cross-origin request blocked", code="csrf_failed")

    if sess.csrf_token_hash:
        header_csrf = request.headers.get("X-CSRF-Token", "")
        if not header_csrf or not constant_time_compare(
            hash_token(header_csrf), sess.csrf_token_hash
        ):
            raise ForbiddenError("Missing or invalid X-CSRF-Token", code="csrf_failed")


def require_permission(
    action: str,
) -> Callable[..., Coroutine[Any, Any, Principal]]:
    """FastAPI dependency enforcing `authz.can(principal, action)` on every protected route."""

    async def _dependency(
        principal: Principal | None = Depends(get_current_principal),
    ) -> Principal:
        if principal is None:
            raise UnauthorizedError()
        decision = can(principal, action)
        if not decision.allow:
            raise ForbiddenError(decision.reason)
        return principal

    _dependency.__dict__["_required_permission"] = action
    return _dependency


async def authorize_project(
    session: AsyncSession,
    principal: Principal,
    project_id: uuid.UUID,
    action: str,
) -> Project:
    """Fetch project and enforce tenant + project-member authorization without IDOR leakage."""
    project = await session.get(Project, project_id)
    if project is None:
        raise NotFoundError(f"Project '{project_id}' not found")

    if principal.auth_method == "local":
        return project

    if project.org_id is not None and not principal.is_superadmin:
        if principal.org_id != project.org_id:
            # Return 404 to prevent cross-tenant existence leakage
            raise NotFoundError(f"Project '{project_id}' not found")
        org = await session.get(Organization, project.org_id)
        if org is not None and org.disabled:
            raise ForbiddenError("Organization is disabled")

    if project.disabled and not principal.is_superadmin:
        raise ForbiddenError("Project is disabled by administrator")

    pm = (
        await session.execute(
            select(ProjectMember).where(
                ProjectMember.project_id == project_id,
                ProjectMember.user_id == principal.user_id,
            )
        )
    ).scalar_one_or_none()

    decision = can(
        principal,
        action,
        Resource(
            kind="project",
            id=project.id,
            org_id=project.org_id,
            project_role=pm.role if pm else None,
        ),
    )
    if not decision.allow:
        raise ForbiddenError(decision.reason)
    return project


async def authorize_task(
    session: AsyncSession,
    principal: Principal,
    task_id: uuid.UUID,
    action: str,
) -> Task:
    """Fetch task and enforce tenant + project-member authorization without IDOR leakage."""
    task = await session.get(Task, task_id)
    if task is None:
        raise NotFoundError(f"Task '{task_id}' not found")
    if principal.auth_method == "local":
        return task
    try:
        await authorize_project(session, principal, task.project_id, action)
    except NotFoundError as exc:
        raise NotFoundError(f"Task '{task_id}' not found") from exc
    return task


async def get_ws_principal(
    websocket: WebSocket,
    ticket: str | None = None,
) -> Principal:
    """Authenticate WebSocket connections via one-time short-lived tickets in server mode."""
    settings: Settings = websocket.app.state.settings
    if settings.app_mode == "local" and not ticket:
        return local_principal()

    if not ticket:
        raise UnauthorizedError("WebSocket ticket required")

    ticket_hash = hash_token(ticket)
    session_factory = websocket.app.state.session_factory
    async with session_factory() as session:
        row = (
            await session.execute(select(WsTicket).where(WsTicket.token_hash == ticket_hash))
        ).scalar_one_or_none()
        now = utcnow()
        if row is None or row.used_at is not None or _as_utc(row.expires_at) <= now:
            raise UnauthorizedError("Invalid, used, or expired WebSocket ticket")

        row.used_at = now
        session.add(row)
        user = await session.get(User, row.user_id)
        if user is None or not user.is_active:
            await session.commit()
            raise UnauthorizedError("User account disabled")
        await session.commit()
        return await _principal_for_user(
            session,
            user,
            auth_method="session",
            scopes=frozenset({"read", "write", "admin"}),
        )
