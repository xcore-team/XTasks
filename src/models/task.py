"""
Modèles ORM du plugin tasks.

Tables :
  - tasks            : tâche principale
  - task_assignees   : assignés multiples par tâche (avec rôle optionnel)
  - task_comments    : commentaires (soft-delete)
  - task_watchers    : abonnés aux notifications (unique par task+user)
  - task_activities  : journal d'audit complet — qui a fait quoi et quand

Compatibilité : optimisé PostgreSQL (index composites, JSONB, DateTime tz-aware),
fonctionnel sur SQLite en développement (types dégradés gracieusement).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import JSON

from .base import ModelBase, TenantMixin
from .enums import TaskPriority, TaskStatus, TaskType

# JSONB sur PostgreSQL, JSON standard sur SQLite
_JSON = JSONB().with_variant(JSON(), "sqlite")


# ---------------------------------------------------------------------------
# Task
# ---------------------------------------------------------------------------


class Task(TenantMixin, ModelBase):
    """
    Tâche principale.

    - Multi-assignement via task_assignees (table de jointure avec rôle).
    - assignor_id : unique, celui qui a créé/assigné la tâche.
    - Sous-tâches via parent_task_id (auto-référentiel) — chaque sous-tâche
      a ses propres assignés indépendants.
    """

    __tablename__ = "tasks"

    # ── Identité ─────────────────────────────────────────────────────────────

    title: Mapped[str] = mapped_column(String(200), nullable=False)

    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    type: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        default=TaskType.TASK,
        index=True,
    )

    category: Mapped[Optional[str]] = mapped_column(
        String(100), nullable=True, index=True
    )

    tags: Mapped[Optional[List[str]]] = mapped_column(_JSON, nullable=True)

    # ── Contexte organisationnel ──────────────────────────────────────────────

    project_id: Mapped[Optional[str]] = mapped_column(
        String(36), nullable=True, index=True
    )

    branch_id: Mapped[Optional[str]] = mapped_column(
        String(36), nullable=True, index=True
    )

    related_module: Mapped[Optional[str]] = mapped_column(
        String(100), nullable=True, index=True
    )

    parent_task_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("tasks.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    # ── Responsable de l'assignation ─────────────────────────────────────────

    # Unique : la personne qui a créé / assigné la tâche
    assignor_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)

    # ── Statut & priorité ────────────────────────────────────────────────────

    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=TaskStatus.PENDING,
        index=True,
    )

    priority: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=TaskPriority.NORMAL,
        index=True,
    )

    # ── Dates ────────────────────────────────────────────────────────────────

    start_date: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    due_date: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        index=True,
    )

    completed_date: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # ── Archivage ────────────────────────────────────────────────────────────

    is_archived: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        index=True,
    )

    archived_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    archived_by: Mapped[Optional[str]] = mapped_column(
        String(36),
        nullable=True,
    )

    # ── Suivi du temps ───────────────────────────────────────────────────────

    estimated_hours: Mapped[Optional[float]] = mapped_column(Float, nullable=True)

    spent_hours: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    # 0–100
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # ── Données structurées ──────────────────────────────────────────────────

    # [{id, text, completed, order}]
    steps: Mapped[Optional[List[Dict[str, Any]]]] = mapped_column(_JSON, nullable=True)

    extra_metadata: Mapped[Optional[Dict[str, Any]]] = mapped_column(
        _JSON, nullable=True
    )

    # ── Relations ────────────────────────────────────────────────────────────

    assignees: Mapped[List["TaskAssignee"]] = relationship(
        "TaskAssignee",
        back_populates="task",
        cascade="all, delete-orphan",
        lazy="raise",
    )

    subtasks: Mapped[List["Task"]] = relationship(
        "Task",
        back_populates="parent",
        foreign_keys=[parent_task_id],
        cascade="all, delete-orphan",
        lazy="raise",
    )

    parent: Mapped[Optional["Task"]] = relationship(
        "Task",
        back_populates="subtasks",
        foreign_keys=[parent_task_id],
        remote_side="Task.id",
        lazy="raise",
    )

    comments: Mapped[List["TaskComment"]] = relationship(
        "TaskComment",
        back_populates="task",
        cascade="all, delete-orphan",
        lazy="raise",
        order_by="TaskComment.created_at",
    )

    watchers: Mapped[List["TaskWatcher"]] = relationship(
        "TaskWatcher",
        back_populates="task",
        cascade="all, delete-orphan",
        lazy="raise",
    )

    activities: Mapped[List["TaskActivity"]] = relationship(
        "TaskActivity",
        back_populates="task",
        cascade="all, delete-orphan",
        lazy="raise",
        order_by="TaskActivity.created_at",
    )

    # ── Contraintes & index ──────────────────────────────────────────────────

    __table_args__ = (
        Index("idx_task_tenant_status", "tenant_id", "status"),
        Index("idx_task_tenant_assignor", "tenant_id", "assignor_id"),
        Index("idx_task_tenant_project", "tenant_id", "project_id"),
        Index("idx_task_tenant_branch", "tenant_id", "branch_id"),
        Index("idx_task_tenant_due", "tenant_id", "due_date"),
        Index("idx_task_tenant_priority_status", "tenant_id", "priority", "status"),
        CheckConstraint(
            "progress >= 0 AND progress <= 100", name="ck_task_progress_range"
        ),
        CheckConstraint("spent_hours >= 0", name="ck_task_spent_hours_positive"),
        CheckConstraint(
            "estimated_hours IS NULL OR estimated_hours > 0",
            name="ck_task_estimated_hours_positive",
        ),
    )

    # ── Helpers ──────────────────────────────────────────────────────────────

    def is_overdue(self) -> bool:
        if not self.due_date or self.status in (
            TaskStatus.COMPLETED,
            TaskStatus.CANCELLED,
        ):
            return False
        from datetime import timezone

        now = datetime.now(timezone.utc)
        due = self.due_date
        # SQLite stocke les datetimes sans tz — on normalise
        if due.tzinfo is None:
            due = due.replace(tzinfo=timezone.utc)
        return now > due

    def __repr__(self) -> str:
        return f"<Task(id={self.id}, title={self.title!r}, status={self.status})>"


# ---------------------------------------------------------------------------
# TaskAssignee — multi-assignement
# ---------------------------------------------------------------------------


class TaskAssignee(ModelBase):
    """
    Assigné à une tâche.

    Plusieurs utilisateurs peuvent être assignés à la même tâche.
    Le rôle optionnel permet de distinguer lead / reviewer / contributor.
    Contrainte unique (task_id, user_id) — un utilisateur ne peut être
    assigné qu'une seule fois à la même tâche.
    Les sous-tâches ont leurs propres TaskAssignee indépendants.
    """

    __tablename__ = "task_assignees"

    task_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("tasks.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    user_id: Mapped[str] = mapped_column(String(36), nullable=False)

    tenant_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)

    # "lead", "reviewer", "contributor" — libre, nullable
    role: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)

    task: Mapped["Task"] = relationship(
        "Task", back_populates="assignees", lazy="raise"
    )

    __table_args__ = (
        UniqueConstraint("task_id", "user_id", name="uq_assignee_task_user"),
        Index("idx_assignee_tenant_user", "tenant_id", "user_id"),
    )

    def __repr__(self) -> str:
        return f"<TaskAssignee(task_id={self.task_id}, user_id={self.user_id}, role={self.role!r})>"


# ---------------------------------------------------------------------------
# TaskComment
# ---------------------------------------------------------------------------


class TaskComment(TenantMixin, ModelBase):
    """
    Commentaire sur une tâche.
    Soft-delete via is_deleted — conservé pour l'intégrité de l'audit.
    """

    __tablename__ = "task_comments"

    task_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("tasks.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    author_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)

    content: Mapped[str] = mapped_column(Text, nullable=False)

    edited_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    is_deleted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    task: Mapped["Task"] = relationship("Task", back_populates="comments", lazy="raise")

    __table_args__ = (
        Index("idx_comment_task_created", "task_id", "created_at"),
        Index("idx_comment_tenant_author", "tenant_id", "author_id"),
    )

    def __repr__(self) -> str:
        return f"<TaskComment(id={self.id}, task_id={self.task_id}, deleted={self.is_deleted})>"


# ---------------------------------------------------------------------------
# TaskWatcher
# ---------------------------------------------------------------------------


class TaskWatcher(ModelBase):
    """
    Abonné aux notifications d'une tâche.
    Tous les assignés et l'assignor sont ajoutés automatiquement à la création.
    """

    __tablename__ = "task_watchers"

    task_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("tasks.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    user_id: Mapped[str] = mapped_column(String(36), nullable=False)

    tenant_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)

    task: Mapped["Task"] = relationship("Task", back_populates="watchers", lazy="raise")

    __table_args__ = (
        UniqueConstraint("task_id", "user_id", name="uq_watcher_task_user"),
        Index("idx_watcher_tenant_user", "tenant_id", "user_id"),
    )

    def __repr__(self) -> str:
        return f"<TaskWatcher(task_id={self.task_id}, user_id={self.user_id})>"


# ---------------------------------------------------------------------------
# TaskActivity — journal d'audit
# ---------------------------------------------------------------------------


class TaskActivity(ModelBase):
    """
    Journal d'audit complet : qui a fait quoi et quand sur une tâche.

    Exemples :
      action=created                               → création
      action=status_changed  field=status          → old=pending / new=in_progress
      action=assigned        field=assignee_ids    → new={user_id, role}
      action=reassigned      field=assignee_ids    → old={user_id} retiré
      action=field_updated   field=due_date        → old=2026-01-01 / new=2026-02-01
      action=progress_updated field=progress       → old=30 / new=75
      action=commented                             → note=id du commentaire
    """

    __tablename__ = "task_activities"

    task_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("tasks.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    tenant_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)

    # Qui a déclenché l'action (user_id ou "system")
    actor_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)

    action: Mapped[str] = mapped_column(String(50), nullable=False, index=True)

    field: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)

    old_value: Mapped[Optional[Dict[str, Any]]] = mapped_column(_JSON, nullable=True)
    new_value: Mapped[Optional[Dict[str, Any]]] = mapped_column(_JSON, nullable=True)

    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    task: Mapped["Task"] = relationship(
        "Task", back_populates="activities", lazy="raise"
    )

    __table_args__ = (
        Index("idx_activity_task_created", "task_id", "created_at"),
        Index("idx_activity_tenant_actor", "tenant_id", "actor_id"),
        Index("idx_activity_tenant_action", "tenant_id", "action"),
        Index("idx_activity_tenant_created", "tenant_id", "created_at"),
    )

    def __repr__(self) -> str:
        return (
            f"<TaskActivity(task_id={self.task_id}, action={self.action!r},"
            f" actor={self.actor_id}, field={self.field!r})>"
        )
