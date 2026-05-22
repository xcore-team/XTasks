"""
schemas.py — Schémas Pydantic v2 pour le plugin task_manager.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field, field_validator


# ── Enums (réexportés pour les routes) ────────────────────────────────────────

from .models import CommentType, TaskPriority, TaskStatus


# ── Shared ────────────────────────────────────────────────────────────────────

class PaginationParams(BaseModel):
    page: int = Field(1, ge=1)
    page_size: int = Field(20, ge=1, le=100)

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.page_size


class PaginatedResponse(BaseModel):
    items: list[Any]
    total: int
    page: int
    page_size: int
    pages: int


# ── Task ─────────────────────────────────────────────────────────────────────

class TaskCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=255)
    description: Optional[str] = None
    priority: TaskPriority = TaskPriority.MEDIUM
    due_date: Optional[datetime] = None
    team_id: Optional[str] = None
    tags: list[str] = Field(default_factory=list)
    assignee_ids: list[str] = Field(default_factory=list)


class TaskUpdate(BaseModel):
    title: Optional[str] = Field(None, min_length=1, max_length=255)
    description: Optional[str] = None
    priority: Optional[TaskPriority] = None
    due_date: Optional[datetime] = None
    team_id: Optional[str] = None


class TaskStatusUpdate(BaseModel):
    status: TaskStatus
    comment: Optional[str] = None  # commentaire optionnel lors du changement


class TaskProgressUpdate(BaseModel):
    progress: int = Field(..., ge=0, le=100)


class AssignPayload(BaseModel):
    user_ids: list[str] = Field(..., min_length=1)


class UnassignPayload(BaseModel):
    user_id: str


class AssigneeOut(BaseModel):
    user_id: str
    assigned_at: datetime
    assigned_by: str

    model_config = {"from_attributes": True}


class TaskOut(BaseModel):
    id: str
    title: str
    description: Optional[str]
    priority: str
    status: str
    progress: int
    due_date: Optional[datetime]
    created_by: str
    team_id: Optional[str]
    is_deleted: bool
    created_at: datetime
    updated_at: datetime
    completed_at: Optional[datetime]
    assignees: list[AssigneeOut] = []
    tags: list[str] = []

    model_config = {"from_attributes": True}

    @classmethod
    def from_orm_with_tags(cls, task) -> "TaskOut":
        data = {
            "id": task.id,
            "title": task.title,
            "description": task.description,
            "priority": task.priority,
            "status": task.status,
            "progress": task.progress,
            "due_date": task.due_date,
            "created_by": task.created_by,
            "team_id": task.team_id,
            "is_deleted": task.is_deleted,
            "created_at": task.created_at,
            "updated_at": task.updated_at,
            "completed_at": task.completed_at,
            "assignees": [
                AssigneeOut(
                    user_id=a.user_id,
                    assigned_at=a.assigned_at,
                    assigned_by=a.assigned_by,
                )
                for a in task.assignees
            ],
            "tags": [t.name for t in task.tags],
        }
        return cls(**data)


# ── TaskFilters ───────────────────────────────────────────────────────────────

class TaskFilters(BaseModel):
    status: Optional[TaskStatus] = None
    priority: Optional[TaskPriority] = None
    assigned_to: Optional[str] = None
    team_id: Optional[str] = None
    created_by: Optional[str] = None
    overdue_only: bool = False
    search: Optional[str] = None  # recherche full-text sur title/description


# ── Comments ─────────────────────────────────────────────────────────────────

class CommentCreate(BaseModel):
    content: str = Field(..., min_length=1)
    comment_type: CommentType = CommentType.COMMENT


class CommentOut(BaseModel):
    id: str
    task_id: str
    user_id: str
    content: str
    comment_type: str
    is_deleted: bool
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


# ── Dashboard ─────────────────────────────────────────────────────────────────

class DashboardStats(BaseModel):
    open_tasks: int
    done_tasks: int
    overdue_tasks: int
    in_progress_tasks: int
    blocked_tasks: int
    avg_completion_time_hours: Optional[float]
    load_by_user: dict[str, int]       # user_id → nb tâches actives
    tasks_by_priority: dict[str, int]  # priority → count
    tasks_by_status: dict[str, int]    # status → count