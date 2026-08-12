"""initial — création de toutes les tables du plugin xtasks

Revision ID: 0001_initial
Revises:
Create Date: 2026-06-21

Tables créées :
  - tasks
  - task_assignees
  - task_comments
  - task_watchers
  - task_activities
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembics import op

revision: str = "0001_initial"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ── tasks ─────────────────────────────────────────────────────────────────
    op.create_table(
        "tasks",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        # TenantMixin
        sa.Column("tenant_id", sa.String(36), nullable=False),
        # Identité
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("description", sa.Text, nullable=True),
        sa.Column("type", sa.String(50), nullable=False, server_default="task"),
        sa.Column("category", sa.String(100), nullable=True),
        sa.Column("tags", sa.JSON, nullable=True),
        # Contexte
        sa.Column("project_id", sa.String(36), nullable=True),
        sa.Column("branch_id", sa.String(36), nullable=True),
        sa.Column("related_module", sa.String(100), nullable=True),
        sa.Column("parent_task_id", sa.Integer,
                  sa.ForeignKey("tasks.id", ondelete="SET NULL"),
                  nullable=True),
        # Responsable
        sa.Column("assignor_id", sa.String(36), nullable=False),
        # Statut & priorité
        sa.Column("status", sa.String(20), nullable=False,
                  server_default="pending"),
        sa.Column("priority", sa.String(20), nullable=False,
                  server_default="normal"),
        # Dates
        sa.Column("start_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("due_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_date", sa.DateTime(timezone=True), nullable=True),
        # Archivage
        sa.Column("is_archived", sa.Boolean, nullable=False,
                  server_default=sa.false()),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("archived_by", sa.String(36), nullable=True),
        # Suivi du temps
        sa.Column("estimated_hours", sa.Float, nullable=True),
        sa.Column("spent_hours", sa.Float, nullable=False,
                  server_default="0.0"),
        sa.Column("progress", sa.Integer, nullable=False, server_default="0"),
        # Données structurées
        sa.Column("steps", sa.JSON, nullable=True),
        sa.Column("extra_metadata", sa.JSON, nullable=True),
        # Contraintes
        sa.CheckConstraint("progress >= 0 AND progress <= 100",
                           name="ck_task_progress_range"),
        sa.CheckConstraint("spent_hours >= 0",
                           name="ck_task_spent_hours_positive"),
        sa.CheckConstraint("estimated_hours IS NULL OR estimated_hours > 0",
                           name="ck_task_estimated_hours_positive"),
    )

    op.create_index("ix_tasks_tenant_id", "tasks", ["tenant_id"])
    op.create_index("ix_tasks_type", "tasks", ["type"])
    op.create_index("ix_tasks_category", "tasks", ["category"])
    op.create_index("ix_tasks_project_id", "tasks", ["project_id"])
    op.create_index("ix_tasks_branch_id", "tasks", ["branch_id"])
    op.create_index("ix_tasks_related_module", "tasks", ["related_module"])
    op.create_index("ix_tasks_parent_task_id", "tasks", ["parent_task_id"])
    op.create_index("ix_tasks_assignor_id", "tasks", ["assignor_id"])
    op.create_index("ix_tasks_status", "tasks", ["status"])
    op.create_index("ix_tasks_priority", "tasks", ["priority"])
    op.create_index("ix_tasks_due_date", "tasks", ["due_date"])
    op.create_index("ix_tasks_is_archived", "tasks", ["is_archived"])
    # Index composites
    op.create_index("idx_task_tenant_status",
                    "tasks", ["tenant_id", "status"])
    op.create_index("idx_task_tenant_assignor",
                    "tasks", ["tenant_id", "assignor_id"])
    op.create_index("idx_task_tenant_project",
                    "tasks", ["tenant_id", "project_id"])
    op.create_index("idx_task_tenant_branch",
                    "tasks", ["tenant_id", "branch_id"])
    op.create_index("idx_task_tenant_due",
                    "tasks", ["tenant_id", "due_date"])
    op.create_index("idx_task_tenant_priority_status",
                    "tasks", ["tenant_id", "priority", "status"])

    # ── task_assignees ────────────────────────────────────────────────────────
    op.create_table(
        "task_assignees",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("task_id", sa.Integer,
                  sa.ForeignKey("tasks.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.Column("role", sa.String(50), nullable=True),
        sa.UniqueConstraint("task_id", "user_id",
                            name="uq_assignee_task_user"),
    )
    op.create_index("ix_task_assignees_task_id",
                    "task_assignees", ["task_id"])
    op.create_index("ix_task_assignees_tenant_id",
                    "task_assignees", ["tenant_id"])
    op.create_index("idx_assignee_tenant_user",
                    "task_assignees", ["tenant_id", "user_id"])

    # ── task_comments ─────────────────────────────────────────────────────────
    op.create_table(
        "task_comments",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.Column("task_id", sa.Integer,
                  sa.ForeignKey("tasks.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("author_id", sa.String(36), nullable=False),
        sa.Column("content", sa.Text, nullable=False),
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_deleted", sa.Boolean, nullable=False,
                  server_default=sa.false()),
    )
    op.create_index("ix_task_comments_tenant_id",
                    "task_comments", ["tenant_id"])
    op.create_index("ix_task_comments_task_id",
                    "task_comments", ["task_id"])
    op.create_index("ix_task_comments_author_id",
                    "task_comments", ["author_id"])
    op.create_index("idx_comment_task_created",
                    "task_comments", ["task_id", "created_at"])
    op.create_index("idx_comment_tenant_author",
                    "task_comments", ["tenant_id", "author_id"])

    # ── task_watchers ─────────────────────────────────────────────────────────
    op.create_table(
        "task_watchers",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("task_id", sa.Integer,
                  sa.ForeignKey("tasks.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.UniqueConstraint("task_id", "user_id",
                            name="uq_watcher_task_user"),
    )
    op.create_index("ix_task_watchers_task_id",
                    "task_watchers", ["task_id"])
    op.create_index("ix_task_watchers_tenant_id",
                    "task_watchers", ["tenant_id"])
    op.create_index("idx_watcher_tenant_user",
                    "task_watchers", ["tenant_id", "user_id"])

    # ── task_activities ───────────────────────────────────────────────────────
    op.create_table(
        "task_activities",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("task_id", sa.Integer,
                  sa.ForeignKey("tasks.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.Column("actor_id", sa.String(36), nullable=False),
        sa.Column("action", sa.String(50), nullable=False),
        sa.Column("field", sa.String(100), nullable=True),
        sa.Column("old_value", sa.JSON, nullable=True),
        sa.Column("new_value", sa.JSON, nullable=True),
        sa.Column("note", sa.Text, nullable=True),
    )
    op.create_index("ix_task_activities_task_id",
                    "task_activities", ["task_id"])
    op.create_index("ix_task_activities_tenant_id",
                    "task_activities", ["tenant_id"])
    op.create_index("ix_task_activities_actor_id",
                    "task_activities", ["actor_id"])
    op.create_index("ix_task_activities_action",
                    "task_activities", ["action"])
    op.create_index("idx_activity_task_created",
                    "task_activities", ["task_id", "created_at"])
    op.create_index("idx_activity_tenant_actor",
                    "task_activities", ["tenant_id", "actor_id"])
    op.create_index("idx_activity_tenant_action",
                    "task_activities", ["tenant_id", "action"])
    op.create_index("idx_activity_tenant_created",
                    "task_activities", ["tenant_id", "created_at"])


def downgrade() -> None:
    op.drop_table("task_activities")
    op.drop_table("task_watchers")
    op.drop_table("task_comments")
    op.drop_table("task_assignees")
    op.drop_table("tasks")
