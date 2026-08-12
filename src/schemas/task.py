"""Schémas Pydantic pour les tâches."""

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

from ..models.enums import TaskPriority, TaskStatus, TaskType


def _camel_config() -> ConfigDict:
    return ConfigDict(
        from_attributes=True,
        alias_generator=to_camel,
        populate_by_name=True,
    )


# ---------------------------------------------------------------------------
# Sous-structures
# ---------------------------------------------------------------------------


class TaskStep(BaseModel):
    """Élément de la checklist d'une tâche."""

    model_config = _camel_config()

    id: str = Field(..., description="Identifiant unique de l'étape")
    text: str = Field(..., min_length=1, max_length=500)
    completed: bool = False
    order: int = Field(default=0, ge=0)


# ---------------------------------------------------------------------------
# Assigné (sous-structure)
# ---------------------------------------------------------------------------


class TaskAssigneeIn(BaseModel):
    """Assigné à fournir lors de la création ou modification."""

    model_config = _camel_config()

    user_id: str = Field(..., min_length=1, max_length=36)
    role: Optional[str] = Field(
        None, max_length=50, description="lead, reviewer, contributor…"
    )


class TaskAssigneeOut(BaseModel):
    """Assigné retourné dans les réponses."""

    model_config = _camel_config()

    user_id: str
    role: Optional[str]
    created_at: datetime


# ---------------------------------------------------------------------------
# Création
# ---------------------------------------------------------------------------


class TaskCreate(BaseModel):
    """Payload de création. tenant_id injecté par le contexte auth."""

    model_config = _camel_config()

    title: str = Field(..., min_length=1, max_length=200)
    description: Optional[str] = Field(None, max_length=5000)

    type: TaskType = Field(default=TaskType.TASK)
    category: Optional[str] = Field(None, max_length=100)
    tags: Optional[List[str]] = Field(None, max_items=20)

    project_id: Optional[str] = Field(None, max_length=36)
    branch_id: Optional[str] = Field(None, max_length=36)
    related_module: Optional[str] = Field(None, max_length=100)
    parent_task_id: Optional[int] = None

    # Au moins un assigné obligatoire
    assignees: List[TaskAssigneeIn] = Field(..., min_length=1, max_items=50)
    assignor_id: str = Field(..., min_length=1, max_length=36)

    priority: TaskPriority = Field(default=TaskPriority.NORMAL)

    start_date: Optional[datetime] = None
    due_date: Optional[datetime] = None

    estimated_hours: Optional[float] = Field(None, gt=0, le=9999)

    steps: Optional[List[TaskStep]] = Field(None, max_items=100)

    @field_validator("due_date")
    @classmethod
    def due_after_start(cls, v: Optional[datetime], info: Any) -> Optional[datetime]:
        start = info.data.get("start_date")
        if v and start and v <= start:
            raise ValueError("due_date doit être postérieure à start_date")
        return v

    @field_validator("tags")
    @classmethod
    def tags_not_empty(cls, v: Optional[List[str]]) -> Optional[List[str]]:
        if v is not None:
            v = [t.strip() for t in v if t.strip()]
        return v or None

    @field_validator("assignees")
    @classmethod
    def no_duplicate_assignees(cls, v: List[TaskAssigneeIn]) -> List[TaskAssigneeIn]:
        seen = set()
        for a in v:
            if a.user_id in seen:
                raise ValueError(f"user_id {a.user_id!r} en doublon dans assignees")
            seen.add(a.user_id)
        return v


# ---------------------------------------------------------------------------
# Mise à jour partielle
# ---------------------------------------------------------------------------


class TaskUpdate(BaseModel):
    """Patch partiel — seuls les champs fournis sont modifiés."""

    model_config = _camel_config()

    title: Optional[str] = Field(None, min_length=1, max_length=200)
    description: Optional[str] = Field(None, max_length=5000)

    type: Optional[TaskType] = None
    category: Optional[str] = Field(None, max_length=100)
    tags: Optional[List[str]] = Field(None, max_items=20)

    project_id: Optional[str] = Field(None, max_length=36)
    branch_id: Optional[str] = Field(None, max_length=36)
    related_module: Optional[str] = Field(None, max_length=100)
    parent_task_id: Optional[int] = None

    # Remplace la liste complète des assignés (null = pas de changement)
    assignees: Optional[List[TaskAssigneeIn]] = Field(None, max_items=50)

    @field_validator("assignees")
    @classmethod
    def no_duplicate_assignees(
        cls, v: Optional[List[TaskAssigneeIn]]
    ) -> Optional[List[TaskAssigneeIn]]:
        if v is None:
            return v
        seen: set[str] = set()
        for a in v:
            if a.user_id in seen:
                raise ValueError(f"user_id {a.user_id!r} en doublon dans assignees")
            seen.add(a.user_id)
        return v

    priority: Optional[TaskPriority] = None

    start_date: Optional[datetime] = None
    due_date: Optional[datetime] = None

    estimated_hours: Optional[float] = Field(None, gt=0, le=9999)

    steps: Optional[List[TaskStep]] = Field(None, max_items=100)

    @field_validator("tags")
    @classmethod
    def tags_not_empty(cls, v: Optional[List[str]]) -> Optional[List[str]]:
        if v is not None:
            v = [t.strip() for t in v if t.strip()]
        return v or None


# ---------------------------------------------------------------------------
# Changement de statut (endpoint dédié)
# ---------------------------------------------------------------------------


class TaskStatusUpdate(BaseModel):
    """Transition de statut avec raison optionnelle."""

    model_config = _camel_config()

    status: TaskStatus
    reason: Optional[str] = Field(None, max_length=500)


# ---------------------------------------------------------------------------
# Assignation (endpoints dédiés)
# ---------------------------------------------------------------------------


class TaskAssignPayload(BaseModel):
    """Ajoute un ou plusieurs assignés à une tâche."""

    model_config = _camel_config()

    user_ids: List[str] = Field(..., min_length=1, max_items=50)
    role: Optional[str] = Field(None, max_length=50)


class TaskUnassignPayload(BaseModel):
    """Retire un assigné d'une tâche."""

    model_config = _camel_config()

    user_id: str = Field(..., min_length=1, max_length=36)


# ---------------------------------------------------------------------------
# Checklist / étapes (endpoints dédiés)
# ---------------------------------------------------------------------------


class StepCreate(BaseModel):
    """Nouvelle étape de checklist."""

    model_config = _camel_config()

    text: str = Field(..., min_length=1, max_length=500)
    order: int = Field(default=0, ge=0)


class StepToggle(BaseModel):
    """Coche / décoche une étape."""

    model_config = _camel_config()

    completed: bool


# ---------------------------------------------------------------------------
# Mise à jour de la progression (endpoint dédié)
# ---------------------------------------------------------------------------


class TaskProgressUpdate(BaseModel):
    """Mise à jour de la progression et du temps passé."""

    model_config = _camel_config()

    progress: int = Field(..., ge=0, le=100)
    spent_hours: Optional[float] = Field(None, ge=0, le=9999)
    note: Optional[str] = Field(None, max_length=500)


# ---------------------------------------------------------------------------
# Réponses
# ---------------------------------------------------------------------------


class TaskResponse(BaseModel):
    """Réponse complète incluant toutes les données d'une tâche."""

    model_config = _camel_config()

    id: int
    tenant_id: str

    title: str
    description: Optional[str]

    type: str
    category: Optional[str]
    tags: Optional[List[str]]

    project_id: Optional[str]
    branch_id: Optional[str]
    related_module: Optional[str]
    parent_task_id: Optional[int]

    assignees: List[TaskAssigneeOut]
    assignor_id: str

    status: str
    priority: str

    start_date: Optional[datetime]
    due_date: Optional[datetime]
    completed_date: Optional[datetime]

    estimated_hours: Optional[float]
    spent_hours: float
    progress: int

    steps: Optional[List[TaskStep]]
    extra_metadata: Optional[Dict[str, Any]]

    is_overdue: bool = False

    created_at: datetime
    updated_at: datetime


class TaskSummary(BaseModel):
    """Vue allégée pour les listes — sans steps ni metadata."""

    model_config = _camel_config()

    id: int
    tenant_id: str
    title: str
    type: str
    category: Optional[str]
    tags: Optional[List[str]]
    project_id: Optional[str]
    branch_id: Optional[str]
    assignees: List[TaskAssigneeOut]
    assignor_id: str
    status: str
    priority: str
    due_date: Optional[datetime]
    progress: int
    is_overdue: bool = False
    created_at: datetime
    updated_at: datetime


class TaskListResponse(BaseModel):
    """Réponse paginée pour la liste des tâches."""

    model_config = _camel_config()

    items: List[TaskSummary]
    total: int
    page: int
    per_page: int
    total_pages: int


# ---------------------------------------------------------------------------
# Filtres (query params)
# ---------------------------------------------------------------------------


class TaskFilter(BaseModel):
    """Paramètres de filtrage et pagination pour GET /tasks."""

    model_config = _camel_config()

    status: Optional[TaskStatus] = None
    priority: Optional[TaskPriority] = None
    type: Optional[TaskType] = None
    category: Optional[str] = Field(None, max_length=100)

    assignee_id: Optional[str] = Field(None, max_length=36)
    assignor_id: Optional[str] = Field(None, max_length=36)

    project_id: Optional[str] = Field(None, max_length=36)
    branch_id: Optional[str] = Field(None, max_length=36)
    related_module: Optional[str] = Field(None, max_length=100)

    parent_task_id: Optional[int] = None

    # Recherche textuelle sur title / description
    search: Optional[str] = Field(None, max_length=200)

    # Filtres temporels
    due_before: Optional[datetime] = None
    due_after: Optional[datetime] = None
    created_after: Optional[datetime] = None
    created_before: Optional[datetime] = None

    # Tâches en retard uniquement
    overdue_only: bool = False

    # Pagination
    page: int = Field(default=1, ge=1)
    per_page: int = Field(default=20, ge=1, le=100)

    # Tri : champ et direction
    sort_by: str = Field(default="created_at")
    sort_order: str = Field(default="desc", pattern="^(asc|desc)$")

    @field_validator("sort_by")
    @classmethod
    def validate_sort_field(cls, v: str) -> str:
        allowed = {
            "created_at",
            "updated_at",
            "due_date",
            "priority",
            "status",
            "progress",
            "title",
        }
        if v not in allowed:
            raise ValueError(f"Tri autorisé sur : {', '.join(sorted(allowed))}")
        return v
