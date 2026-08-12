"""Schémas Pydantic pour le dashboard / KPIs des tâches."""

from typing import Dict, List

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel


class TaskStatusBreakdown(BaseModel):
    """Répartition des tâches par statut."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    pending: int = 0
    in_progress: int = 0
    blocked: int = 0
    completed: int = 0
    cancelled: int = 0


class TaskPriorityBreakdown(BaseModel):
    """Répartition des tâches par priorité (actives uniquement)."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    low: int = 0
    normal: int = 0
    high: int = 0
    critical: int = 0


class UserWorkload(BaseModel):
    """Charge de travail par utilisateur (tâches actives assignées)."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    user_id: str
    active_tasks: int
    overdue_tasks: int
    completed_this_month: int


class TaskDashboard(BaseModel):
    """KPIs consolidés pour le tenant courant."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    # Volumes
    total_tasks: int
    active_tasks: int  # pending + in_progress + blocked
    overdue_tasks: int  # actives dépassant leur due_date
    completed_this_month: int
    cancelled_this_month: int

    # Répartitions
    by_status: TaskStatusBreakdown
    by_priority: TaskPriorityBreakdown

    # Suivi du temps (tâches avec estimation)
    avg_progress: float  # progression moyenne (0–100)
    total_estimated_hours: float
    total_spent_hours: float

    # Taux de complétion dans les délais (sur les 30 derniers jours)
    on_time_completion_rate: float  # 0.0–1.0

    # Charge par utilisateur (top 10 assignees)
    workload: List[UserWorkload]

    # Répartition par projet (project_id → nb de tâches actives)
    tasks_by_project: Dict[str, int]
