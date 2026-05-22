"""
models.py — Modèles SQLAlchemy async pour le plugin task_manager.

Tables :
  tasks            — tâches principales
  task_assignees   — utilisateurs assignés à une tâche
  task_comments    — commentaires et notes
  task_history     — journal des modifications
  task_tags        — étiquettes
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum as PyEnum

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _uuid() -> str:
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    pass


# ── Enums ─────────────────────────────────────────────────────────────────────

class TaskStatus(str, PyEnum):
    TODO       = "todo"
    PROGRESS   = "progress"
    REVIEW     = "review"
    BLOCKED    = "blocked"
    DONE       = "done"
    CANCELLED  = "cancelled"
    ARCHIVED   = "archived"


class TaskPriority(str, PyEnum):
    LOW      = "low"
    MEDIUM   = "medium"
    HIGH     = "high"
    CRITICAL = "critical"


class CommentType(str, PyEnum):
    COMMENT  = "comment"   # commentaire collaboratif
    NOTE     = "note"      # note manager
    INTERNAL = "internal"  # journal interne


# Transitions autorisées (workflow contrôlé)
ALLOWED_TRANSITIONS: dict[TaskStatus, list[TaskStatus]] = {
    TaskStatus.TODO:      [TaskStatus.PROGRESS, TaskStatus.CANCELLED],
    TaskStatus.PROGRESS:  [TaskStatus.REVIEW, TaskStatus.BLOCKED, TaskStatus.DONE, TaskStatus.CANCELLED],
    TaskStatus.REVIEW:    [TaskStatus.DONE, TaskStatus.PROGRESS, TaskStatus.BLOCKED],
    TaskStatus.BLOCKED:   [TaskStatus.PROGRESS, TaskStatus.CANCELLED],
    TaskStatus.DONE:      [TaskStatus.ARCHIVED],
    TaskStatus.CANCELLED: [TaskStatus.ARCHIVED],
    TaskStatus.ARCHIVED:  [],
}


# ── Task ──────────────────────────────────────────────────────────────────────

class Task(Base):
    __tablename__ = "tasks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)

    priority: Mapped[str] = mapped_column(
        Enum(TaskPriority), default=TaskPriority.MEDIUM, nullable=False
    )
    status: Mapped[str] = mapped_column(
        Enum(TaskStatus), default=TaskStatus.TODO, nullable=False, index=True
    )
    progress: Mapped[int] = mapped_column(Integer, default=0)  # 0-100

    due_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    created_by: Mapped[str] = mapped_column(String(36), nullable=False)  # user_id from xcore-auth
    team_id: Mapped[str | None] = mapped_column(String(36), index=True)

    # Suppression logique
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now, nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Relations
    assignees: Mapped[list["TaskAssignee"]] = relationship(
        back_populates="task", cascade="all, delete-orphan"
    )
    comments: Mapped[list["TaskComment"]] = relationship(
        back_populates="task", cascade="all, delete-orphan"
    )
    history: Mapped[list["TaskHistory"]] = relationship(
        back_populates="task", cascade="all, delete-orphan"
    )
    tags: Mapped[list["TaskTag"]] = relationship(
        back_populates="task", cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index("ix_tasks_status_due", "status", "due_date"),
        Index("ix_tasks_created_by", "created_by"),
        Index("ix_tasks_team_status", "team_id", "status"),
    )


# ── TaskAssignee ──────────────────────────────────────────────────────────────

class TaskAssignee(Base):
    __tablename__ = "task_assignees"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    task_id: Mapped[str] = mapped_column(String(36), ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    assigned_by: Mapped[str] = mapped_column(String(36), nullable=False)

    task: Mapped["Task"] = relationship(back_populates="assignees")

    __table_args__ = (UniqueConstraint("task_id", "user_id", name="uq_task_assignee"),)


# ── TaskComment ───────────────────────────────────────────────────────────────

class TaskComment(Base):
    __tablename__ = "task_comments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    task_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[str] = mapped_column(String(36), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    comment_type: Mapped[str] = mapped_column(
        Enum(CommentType), default=CommentType.COMMENT, nullable=False
    )
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now, nullable=False
    )

    task: Mapped["Task"] = relationship(back_populates="comments")


# ── TaskHistory ───────────────────────────────────────────────────────────────

class TaskHistory(Base):
    __tablename__ = "task_history"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    task_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[str] = mapped_column(String(36), nullable=False)
    event: Mapped[str] = mapped_column(String(64), nullable=False)   # ex: "status_changed"
    description: Mapped[str] = mapped_column(Text, nullable=False)
    old_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )

    task: Mapped["Task"] = relationship(back_populates="history")


# ── TaskTag ───────────────────────────────────────────────────────────────────

class TaskTag(Base):
    __tablename__ = "task_tags"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    task_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(64), nullable=False)

    task: Mapped["Task"] = relationship(back_populates="tags")

    __table_args__ = (
        UniqueConstraint("task_id", "name", name="uq_task_tag"),
    )