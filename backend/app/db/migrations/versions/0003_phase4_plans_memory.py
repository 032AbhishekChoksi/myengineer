"""Add Phase 4 tables (plans, plan_step_states, project_briefs, user_notes, clarifications) and task columns.

Revision ID: 0003_phase4_plans_memory
Revises: 0002_phase2_tasks_events
Create Date: 2026-12-20 11:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_phase4_plans_memory"
down_revision: str | None = "0002_phase2_tasks_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("tasks", sa.Column("intent", sa.String(length=32), nullable=True))
    op.add_column("tasks", sa.Column("route_json", sa.JSON(), nullable=True))
    op.add_column("tasks", sa.Column("parent_task_id", sa.Uuid(), nullable=True))
    op.add_column(
        "tasks",
        sa.Column("plan_version", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "tasks",
        sa.Column("state", sa.String(length=32), nullable=False, server_default="queued"),
    )
    op.create_index(op.f("ix_tasks_parent_task_id"), "tasks", ["parent_task_id"], unique=False)
    op.create_index(op.f("ix_tasks_state"), "tasks", ["state"], unique=False)

    op.create_table(
        "plans",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("goal", sa.Text(), nullable=False),
        sa.Column("plan_json", sa.JSON(), nullable=False),
        sa.Column("created_by", sa.String(length=32), nullable=False, server_default="planner"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["task_id"], ["tasks.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("task_id", "version", name="uq_plans_task_version"),
    )
    op.create_index(op.f("ix_plans_task_id"), "plans", ["task_id"], unique=False)

    op.create_table(
        "plan_step_states",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("plan_id", sa.Uuid(), nullable=False),
        sa.Column("step_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cost_usd", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["plan_id"], ["plans.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("plan_id", "step_id", name="uq_step_state_plan_step"),
    )
    op.create_index(
        op.f("ix_plan_step_states_plan_id"), "plan_step_states", ["plan_id"], unique=False
    )

    op.create_table(
        "project_briefs",
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("brief_text", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_task_id", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_task_id"], ["tasks.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("project_id"),
    )

    op.create_table(
        "user_notes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["task_id"], ["tasks.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_user_notes_status"), "user_notes", ["status"], unique=False)
    op.create_index(op.f("ix_user_notes_task_id"), "user_notes", ["task_id"], unique=False)

    op.create_table(
        "clarifications",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("options_json", sa.JSON(), nullable=False),
        sa.Column("answer", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["task_id"], ["tasks.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_clarifications_status"), "clarifications", ["status"], unique=False
    )
    op.create_index(
        op.f("ix_clarifications_task_id"), "clarifications", ["task_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_clarifications_task_id"), table_name="clarifications")
    op.drop_index(op.f("ix_clarifications_status"), table_name="clarifications")
    op.drop_table("clarifications")
    op.drop_index(op.f("ix_user_notes_task_id"), table_name="user_notes")
    op.drop_index(op.f("ix_user_notes_status"), table_name="user_notes")
    op.drop_table("user_notes")
    op.drop_table("project_briefs")
    op.drop_index(op.f("ix_plan_step_states_plan_id"), table_name="plan_step_states")
    op.drop_table("plan_step_states")
    op.drop_index(op.f("ix_plans_task_id"), table_name="plans")
    op.drop_table("plans")
    op.drop_index(op.f("ix_tasks_state"), table_name="tasks")
    op.drop_index(op.f("ix_tasks_parent_task_id"), table_name="tasks")
    op.drop_column("tasks", "state")
    op.drop_column("tasks", "plan_version")
    op.drop_column("tasks", "parent_task_id")
    op.drop_column("tasks", "route_json")
    op.drop_column("tasks", "intent")
