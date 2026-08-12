"""Schémas Pydantic pour le journal d'audit (task_activities)."""

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from ..models.enums import ActivityAction


class ActivityResponse(BaseModel):
    """Entrée du journal d'audit — immuable, jamais modifiée après création."""

    model_config = ConfigDict(
        from_attributes=True,
        alias_generator=to_camel,
        populate_by_name=True,
    )

    id: int
    task_id: int
    tenant_id: str

    actor_id: str
    action: str
    field: Optional[str]

    old_value: Optional[Dict[str, Any]]
    new_value: Optional[Dict[str, Any]]

    note: Optional[str]

    created_at: datetime


class ActivityListResponse(BaseModel):
    """Journal d'activité paginé d'une tâche."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    items: List[ActivityResponse]
    total: int
    page: int
    per_page: int


class ActivityFilter(BaseModel):
    """Filtres pour consulter le journal d'une tâche."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    actor_id: Optional[str] = Field(None, max_length=36)
    action: Optional[ActivityAction] = None
    field: Optional[str] = Field(None, max_length=100)
    after: Optional[datetime] = None
    before: Optional[datetime] = None

    page: int = Field(default=1, ge=1)
    per_page: int = Field(default=50, ge=1, le=200)
