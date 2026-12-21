"""Pure authorization policy function `can(principal, action, resource) -> Decision`."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Literal


@dataclass(frozen=True)
class Principal:
    """Authenticated actor identity and tenant context."""

    user_id: uuid.UUID
    org_id: uuid.UUID | None
    org_role: str = "viewer"  # owner | admin | member | viewer
    is_superadmin: bool = False
    scopes: frozenset[str] = field(default_factory=lambda: frozenset({"read", "write", "admin"}))
    auth_method: Literal["local", "session", "token"] = "session"
    session_id: uuid.UUID | None = None
    email: str = ""


@dataclass(frozen=True)
class Resource:
    """Target resource for authorization checks."""

    kind: str
    id: uuid.UUID | None = None
    org_id: uuid.UUID | None = None
    project_role: str | None = None  # owner | editor | viewer


@dataclass(frozen=True)
class Decision:
    """Result of an authorization check."""

    allow: bool
    reason: str


_READ_ACTIONS = frozenset(
    {
        "projects.read",
        "projects.list",
        "tasks.read",
        "tasks.list",
        "files.read",
        "messages.read",
        "plans.read",
        "research.read",
        "verify.read",
        "context.read",
        "settings.read",
        "usage.read",
        "ws.connect",
        "exports.read",
        "git.read",
        "deploy.read",
        "reports.read",
        "notifications.read",
        "connections.read",
    }
)

_WRITE_ACTIONS = frozenset(
    {
        "projects.create",
        "projects.update",
        "tasks.create",
        "tasks.cancel",
        "tasks.approve",
        "tasks.clarify",
        "tasks.note",
        "tasks.rollback",
        "files.write",
        "messages.create",
        "plans.edit",
        "plans.approve",
        "verify.run",
        "context.write",
        "research.write",
        "git.write",
        "deploy.write",
        "reports.create",
        "notifications.write",
        "connections.write",
    }
)

_ADMIN_ACTIONS = frozenset(
    {
        "projects.delete",
        "projects.members.manage",
        "projects.secrets.write",
        "projects.secrets.read",
        "org.manage",
        "settings.write",
        "tokens.manage",
        "sessions.manage",
        "admin.users",
        "admin.orgs",
        "admin.quotas",
        "admin.audit",
        "admin.kill_switch",
        "admin.evals",
        "git.push",
        "deploy.promote",
    }
)


def _scope_allows(scopes: frozenset[str], action: str) -> bool:
    if "admin" in scopes:
        return True
    if action in _READ_ACTIONS:
        return "read" in scopes or "write" in scopes
    if action in _WRITE_ACTIONS:
        return "write" in scopes
    if action in _ADMIN_ACTIONS:
        return "admin" in scopes
    return False


def can(
    principal: Principal | None,
    action: str,
    resource: Resource | None = None,
) -> Decision:
    """Single authorization choke point. Deny by default."""
    if principal is None:
        return Decision(allow=False, reason="Authentication required")

    if principal.auth_method == "local":
        return Decision(allow=True, reason="Local mode implicit owner")

    if not _scope_allows(principal.scopes, action):
        return Decision(allow=False, reason=f"Token scope does not allow '{action}'")

    # Superadmin bypass for platform admin actions
    if principal.is_superadmin:
        return Decision(allow=True, reason="Superadmin")

    if action.startswith("admin."):
        return Decision(allow=False, reason="Superadmin privileges required")

    # Tenant isolation check
    if resource is not None and resource.org_id is not None:
        if principal.org_id != resource.org_id:
            return Decision(allow=False, reason="Cross-tenant access denied")

    effective_role = (
        resource.project_role
        if (resource is not None and resource.project_role is not None)
        else principal.org_role
    )

    if action in _READ_ACTIONS:
        if effective_role in {"owner", "admin", "member", "editor", "viewer"}:
            return Decision(allow=True, reason=f"Read allowed for role '{effective_role}'")
        return Decision(allow=False, reason="Insufficient role for read")

    if action in _WRITE_ACTIONS:
        if effective_role in {"owner", "admin", "member", "editor"}:
            return Decision(allow=True, reason=f"Write allowed for role '{effective_role}'")
        return Decision(allow=False, reason=f"Role '{effective_role}' cannot perform write actions")

    if action in _ADMIN_ACTIONS:
        if effective_role in {"owner", "admin"}:
            return Decision(allow=True, reason=f"Admin action allowed for role '{effective_role}'")
        return Decision(allow=False, reason=f"Role '{effective_role}' cannot perform admin actions")

    return Decision(allow=False, reason=f"Unknown action '{action}' denied by default")
