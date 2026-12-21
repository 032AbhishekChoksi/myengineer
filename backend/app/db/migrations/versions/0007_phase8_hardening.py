"""Add Phase 8 auth, tenancy, secrets, quotas, leases, and audit tables.

Revision ID: 0007_phase8_hardening
Revises: 0006_phase7_context
Create Date: 2026-12-21 15:20:00
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision: str = "0007_phase8_hardening"
down_revision: str | None = "0006_phase7_context"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "organizations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("slug", sa.String(length=120), nullable=False),
        sa.Column("disabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_organizations_slug"), "organizations", ["slug"], unique=True)

    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("display_name", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("password_hash", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("is_superadmin", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("mfa_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("oidc_sub", sa.String(length=255), nullable=True),
        sa.Column("oidc_issuer", sa.String(length=255), nullable=True),
        sa.Column("failed_login_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_users_email"), "users", ["email"], unique=True)
    op.create_index(op.f("ix_users_oidc_sub"), "users", ["oidc_sub"])

    op.create_table(
        "memberships",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False, server_default="member"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("org_id", "user_id", name="uq_memberships_org_user"),
    )
    op.create_index(op.f("ix_memberships_org_id"), "memberships", ["org_id"])
    op.create_index(op.f("ix_memberships_user_id"), "memberships", ["user_id"])

    op.create_table(
        "project_members",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False, server_default="editor"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "user_id", name="uq_project_members_proj_user"),
    )
    op.create_index(op.f("ix_project_members_project_id"), "project_members", ["project_id"])
    op.create_index(op.f("ix_project_members_user_id"), "project_members", ["user_id"])

    op.create_table(
        "sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=128), nullable=False),
        sa.Column("csrf_token_hash", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("ip_address", sa.String(length=64), nullable=True),
        sa.Column("user_agent", sa.String(length=512), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_sessions_user_id"), "sessions", ["user_id"])
    op.create_index(op.f("ix_sessions_token_hash"), "sessions", ["token_hash"], unique=True)
    op.create_index(op.f("ix_sessions_expires_at"), "sessions", ["expires_at"])

    op.create_table(
        "api_tokens",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("prefix", sa.String(length=24), nullable=False),
        sa.Column("token_hash", sa.String(length=128), nullable=False),
        sa.Column("scopes_json", sa.JSON(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_api_tokens_user_id"), "api_tokens", ["user_id"])
    op.create_index(op.f("ix_api_tokens_org_id"), "api_tokens", ["org_id"])
    op.create_index(op.f("ix_api_tokens_prefix"), "api_tokens", ["prefix"])
    op.create_index(op.f("ix_api_tokens_token_hash"), "api_tokens", ["token_hash"], unique=True)

    op.create_table(
        "mfa_credentials",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("secret_encrypted", sa.Text(), nullable=False),
        sa.Column("recovery_codes_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id"),
    )

    op.create_table(
        "ws_tickets",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=128), nullable=False),
        sa.Column("resource_type", sa.String(length=32), nullable=False),
        sa.Column("resource_id", sa.Uuid(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_ws_tickets_user_id"), "ws_tickets", ["user_id"])
    op.create_index(op.f("ix_ws_tickets_token_hash"), "ws_tickets", ["token_hash"], unique=True)
    op.create_index(op.f("ix_ws_tickets_resource_id"), "ws_tickets", ["resource_id"])

    op.create_table(
        "invites",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False, server_default="member"),
        sa.Column("token_hash", sa.String(length=128), nullable=False),
        sa.Column("invited_by", sa.Uuid(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_invites_org_id"), "invites", ["org_id"])
    op.create_index(op.f("ix_invites_project_id"), "invites", ["project_id"])
    op.create_index(op.f("ix_invites_email"), "invites", ["email"])
    op.create_index(op.f("ix_invites_token_hash"), "invites", ["token_hash"], unique=True)

    op.create_table(
        "audit_logs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("org_id", sa.Uuid(), nullable=True),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("actor_type", sa.String(length=32), nullable=False, server_default="user"),
        sa.Column("action", sa.String(length=128), nullable=False),
        sa.Column("resource_type", sa.String(length=64), nullable=False),
        sa.Column("resource_id", sa.String(length=128), nullable=True),
        sa.Column("outcome", sa.String(length=32), nullable=False, server_default="allow"),
        sa.Column("ip_address", sa.String(length=64), nullable=True),
        sa.Column("user_agent", sa.String(length=512), nullable=True),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column("prev_hash", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("entry_hash", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_audit_logs_seq"), "audit_logs", ["seq"])
    op.create_index(op.f("ix_audit_logs_org_id"), "audit_logs", ["org_id"])
    op.create_index(op.f("ix_audit_logs_actor_id"), "audit_logs", ["actor_id"])
    op.create_index(op.f("ix_audit_logs_action"), "audit_logs", ["action"])
    op.create_index(op.f("ix_audit_logs_resource_type"), "audit_logs", ["resource_type"])
    op.create_index(op.f("ix_audit_logs_entry_hash"), "audit_logs", ["entry_hash"])
    op.create_index(op.f("ix_audit_logs_created_at"), "audit_logs", ["created_at"])

    op.create_table(
        "quotas",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("scope_type", sa.String(length=32), nullable=False),
        sa.Column("scope_id", sa.Uuid(), nullable=False),
        sa.Column("monthly_cost_usd", sa.Float(), nullable=True),
        sa.Column("monthly_tokens", sa.Integer(), nullable=True),
        sa.Column("max_concurrent_tasks", sa.Integer(), nullable=True),
        sa.Column("monthly_sandbox_cpu_s", sa.Integer(), nullable=True),
        sa.Column("max_storage_bytes", sa.Integer(), nullable=True),
        sa.Column("monthly_browser_min", sa.Integer(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scope_type", "scope_id", name="uq_quotas_scope"),
    )
    op.create_index(op.f("ix_quotas_scope_type"), "quotas", ["scope_type"])
    op.create_index(op.f("ix_quotas_scope_id"), "quotas", ["scope_id"])

    op.create_table(
        "quota_usages",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("scope_type", sa.String(length=32), nullable=False),
        sa.Column("scope_id", sa.Uuid(), nullable=False),
        sa.Column("period_ym", sa.String(length=7), nullable=False),
        sa.Column("cost_usd", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sandbox_cpu_s", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("storage_bytes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("browser_min", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scope_type", "scope_id", "period_ym", name="uq_quota_usage_period"),
    )
    op.create_index(op.f("ix_quota_usages_scope_type"), "quota_usages", ["scope_type"])
    op.create_index(op.f("ix_quota_usages_scope_id"), "quota_usages", ["scope_id"])
    op.create_index(op.f("ix_quota_usages_period_ym"), "quota_usages", ["period_ym"])

    op.create_table(
        "key_records",
        sa.Column("key_id", sa.String(length=128), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("key_id"),
    )

    op.create_table(
        "project_secrets",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("encrypted_value", sa.Text(), nullable=False),
        sa.Column("key_id", sa.String(length=128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "name", name="uq_project_secrets_name"),
    )
    op.create_index(op.f("ix_project_secrets_project_id"), "project_secrets", ["project_id"])

    op.create_table(
        "worker_leases",
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("worker_id", sa.String(length=128), nullable=False),
        sa.Column("fencing_token", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("acquired_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["task_id"], ["tasks.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("task_id"),
    )
    op.create_index(op.f("ix_worker_leases_worker_id"), "worker_leases", ["worker_id"])
    op.create_index(op.f("ix_worker_leases_expires_at"), "worker_leases", ["expires_at"])

    op.create_table(
        "idempotency_keys",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("scope_key", sa.String(length=128), nullable=False),
        sa.Column("key", sa.String(length=128), nullable=False),
        sa.Column("request_hash", sa.String(length=128), nullable=False),
        sa.Column("response_status", sa.Integer(), nullable=False, server_default="200"),
        sa.Column("response_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scope_key", "key", name="uq_idempotency_scope_key"),
    )
    op.create_index(op.f("ix_idempotency_keys_scope_key"), "idempotency_keys", ["scope_key"])
    op.create_index(op.f("ix_idempotency_keys_expires_at"), "idempotency_keys", ["expires_at"])

    # Expand columns on existing tables
    op.add_column("projects", sa.Column("org_id", sa.Uuid(), nullable=True))
    op.add_column("projects", sa.Column("worker_affinity", sa.String(length=128), nullable=True))
    op.add_column(
        "projects", sa.Column("disabled", sa.Boolean(), nullable=False, server_default=sa.false())
    )
    op.create_index(op.f("ix_projects_org_id"), "projects", ["org_id"])

    op.add_column(
        "provider_credentials", sa.Column("key_id", sa.String(length=128), nullable=True)
    )
    op.add_column("provider_credentials", sa.Column("org_id", sa.Uuid(), nullable=True))
    op.add_column("provider_credentials", sa.Column("user_id", sa.Uuid(), nullable=True))

    op.add_column("tasks", sa.Column("org_id", sa.Uuid(), nullable=True))
    op.add_column("tasks", sa.Column("created_by", sa.Uuid(), nullable=True))
    op.add_column(
        "tasks", sa.Column("fencing_token", sa.Integer(), nullable=False, server_default="0")
    )
    op.create_index(op.f("ix_tasks_org_id"), "tasks", ["org_id"])

    op.add_column("approvals", sa.Column("resolved_by", sa.Uuid(), nullable=True))

    # Data migration: convert existing local-mode rows into a default org and local user
    conn = op.get_bind()
    proj_count = conn.execute(sa.text("SELECT COUNT(*) FROM projects")).scalar() or 0
    if proj_count > 0:
        now = datetime.now(UTC)
        default_org_id = uuid.uuid4()
        default_user_id = uuid.uuid4()
        conn.execute(
            sa.text(
                "INSERT INTO organizations (id, name, slug, disabled, created_at) "
                "VALUES (:id, :name, :slug, :disabled, :created_at)"
            ),
            {
                "id": default_org_id,
                "name": "Local Workspace",
                "slug": "local",
                "disabled": False,
                "created_at": now,
            },
        )
        conn.execute(
            sa.text(
                "INSERT INTO users (id, email, display_name, password_hash, is_active, is_superadmin, "
                "mfa_enabled, failed_login_attempts, created_at, updated_at) "
                "VALUES (:id, :email, :display_name, NULL, :is_active, :is_superadmin, "
                ":mfa_enabled, 0, :created_at, :updated_at)"
            ),
            {
                "id": default_user_id,
                "email": "local@myengineer.local",
                "display_name": "Local User",
                "is_active": True,
                "is_superadmin": True,
                "mfa_enabled": False,
                "created_at": now,
                "updated_at": now,
            },
        )
        conn.execute(
            sa.text(
                "INSERT INTO memberships (id, org_id, user_id, role, created_at) "
                "VALUES (:id, :org_id, :user_id, 'owner', :created_at)"
            ),
            {
                "id": uuid.uuid4(),
                "org_id": default_org_id,
                "user_id": default_user_id,
                "created_at": now,
            },
        )
        conn.execute(
            sa.text("UPDATE projects SET org_id = :org_id WHERE org_id IS NULL"),
            {"org_id": default_org_id},
        )
        conn.execute(
            sa.text("UPDATE tasks SET org_id = :org_id WHERE org_id IS NULL"),
            {"org_id": default_org_id},
        )


def downgrade() -> None:
    op.drop_column("approvals", "resolved_by")
    op.drop_index(op.f("ix_tasks_org_id"), table_name="tasks")
    op.drop_column("tasks", "fencing_token")
    op.drop_column("tasks", "created_by")
    op.drop_column("tasks", "org_id")
    op.drop_column("provider_credentials", "user_id")
    op.drop_column("provider_credentials", "org_id")
    op.drop_column("provider_credentials", "key_id")
    op.drop_index(op.f("ix_projects_org_id"), table_name="projects")
    op.drop_column("projects", "disabled")
    op.drop_column("projects", "worker_affinity")
    op.drop_column("projects", "org_id")

    for tbl in (
        "idempotency_keys",
        "worker_leases",
        "project_secrets",
        "key_records",
        "quota_usages",
        "quotas",
        "audit_logs",
        "invites",
        "ws_tickets",
        "mfa_credentials",
        "api_tokens",
        "sessions",
        "project_members",
        "memberships",
        "users",
        "organizations",
    ):
        op.drop_table(tbl)
