"""
Schémas Pydantic pour les query parameters des routes xtasks.

Usage avec FastAPI :
    @router.get("/")
    async def list_tasks(q: Annotated[TaskListQuery, Depends()]):
        ...
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Optional

from fastapi import Query
from pydantic import BaseModel, Field, field_validator

from ..models.enums import TaskStatus


class TaskListQuery(BaseModel):
    """Filtres + pagination pour GET /xtasks/."""

    status: Optional[str] = Field(
        None, alias="status", description="Statut de la tâche"
    )
    priority: Optional[str] = Field(
        None, description="Priorité"
    )
    assignee_id: Optional[str] = Field(
        None, alias="assigneeId", description="Filtrer par assignee"
    )
    assignor_id: Optional[str] = Field(
        None, alias="assignorId", description="Filtrer par assignor"
    )
    project_id: Optional[str] = Field(
        None, alias="projectId"
    )
    branch_id: Optional[str] = Field(
        None, alias="branchId"
    )
    related_module: Optional[str] = Field(
        None, alias="relatedModule"
    )
    type: Optional[str] = Field(None, description="Type de tâche")
    category: Optional[str] = None
    overdue_only: bool = Field(
        False, alias="overdueOnly", description="Uniquement les tâches en retard"
    )
    page: int = Field(1, ge=1, description="Page courante")
    per_page: int = Field(
        20, ge=1, le=100, alias="limit", description="Résultats par page"
    )
    sort_by: str = Field(
        "created_at",
        alias="sort",
        description="Champ de tri",
    )
    sort_order: str = Field(
        "desc",
        alias="order",
        pattern="^(asc|desc)$",
        description="Direction du tri",
    )

    model_config = {"populate_by_name": True}


class CommentListQuery(BaseModel):
    """Pagination pour GET /xtasks/{task_id}/comments/."""

    page: int = Field(1, ge=1)
    per_page: int = Field(20, ge=1, le=100, alias="limit")

    model_config = {"populate_by_name": True}


class ActivityListQuery(BaseModel):
    """Filtres pour GET /xtasks/{task_id}/activity."""

    actor_id: Optional[str] = Field(None, alias="actorId")
    action: Optional[str] = None
    field: Optional[str] = None
    after: Optional[str] = None
    before: Optional[str] = None
    page: int = Field(1, ge=1)
    per_page: int = Field(50, ge=1, le=200, alias="limit")

    model_config = {"populate_by_name": True}


class ExportQuery(BaseModel):
    """Filtres pour les endpoints d'export admin."""

    status: Optional[str] = Field(None, alias="status")
    include_archived: bool = Field(False, alias="includeArchived")
    created_after: Optional[datetime] = Field(None, alias="createdAfter")
    created_before: Optional[datetime] = Field(None, alias="createdBefore")

    model_config = {"populate_by_name": True}


class ArchiveQuery(BaseModel):
    """Paramètres pour les endpoints d'archivage."""

    older_than_days: int = Field(
        30, ge=0, alias="olderThanDays"
    )

    model_config = {"populate_by_name": True}


class PurgeQuery(BaseModel):
    """Paramètres pour les endpoints de purge."""

    archived_older_than_days: int = Field(
        90, ge=0, alias="archivedOlderThanDays"
    )
    dry_run: bool = Field(False, alias="dryRun")

    model_config = {"populate_by_name": True}


class PurgeCommentsQuery(BaseModel):
    """Paramètres pour la purge de commentaires."""

    older_than_days: int = Field(180, ge=0, alias="olderThanDays")
    dry_run: bool = Field(False, alias="dryRun")

    model_config = {"populate_by_name": True}


class BulkReassignBody(BaseModel):
    """Body pour POST /xtasks/admin/tasks/bulk-reassign."""

    task_ids: list[int] = Field(..., alias="taskIds", min_length=1)
    from_user_id: str = Field(..., alias="fromUserId")
    to_user_id: str = Field(..., alias="toUserId")
    new_role: Optional[str] = Field(None, alias="newRole")

    model_config = {"populate_by_name": True}


class BatchArchiveBody(BaseModel):
    """Body pour POST /xtasks/admin/archive/batch."""

    task_ids: list[int] = Field(..., alias="taskIds", min_length=1)

    model_config = {"populate_by_name": True}


class ForceStatusQuery(BaseModel):
    """Query params pour PATCH /xtasks/admin/tasks/{id}/force-status."""

    # `str` libre acceptait n'importe quelle valeur, écrite telle quelle en
    # base : un statut hors enum rendait la tâche indéfiniment "en retard"
    # (Task.is_overdue) et bloquait toute transition normale ultérieure
    # (ALLOWED_TRANSITIONS.get(statut_inconnu, []) == vide) — audit xtasks
    # Constat 4.
    status: TaskStatus = Field(..., description="Nouveau statut forcé")
    reason: Optional[str] = Field(None, description="Raison obligatoire recommandée")

    model_config = {"populate_by_name": True}
