"""Route journal d'activité : lecture seule par tâche."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from xcore.sdk import require_permission

from ..schemas.activity import ActivityFilter, ActivityListResponse
from ..schemas.query import ActivityListQuery
from ..services.exceptions import TaskNotFoundError
from .deps import task_svc


def build_activity_router(db, ws=None, events=None) -> APIRouter:
    router = APIRouter(tags=["task-activity"])
    _r = Depends(require_permission("xtasks:tasks:read"))

    def _svc(request: Request):
        return task_svc(db, request, ws=ws, events=events)

    @router.get(
        "/{task_id}/activity",
        response_model=ActivityListResponse,
        dependencies=[_r],
    )
    async def list_task_activity(
        task_id: int,
        request: Request,
        q: Annotated[ActivityListQuery, Depends()],
    ) -> ActivityListResponse:
        """Journal des modifications d'une tâche, filtrable."""
        try:
            filters = ActivityFilter(
                actor_id=q.actor_id,
                action=q.action,
                field=q.field,
                after=q.after,
                before=q.before,
                page=q.page,
                per_page=q.per_page,
            )
            return await _svc(request).list_activities(task_id, filters)
        except TaskNotFoundError:
            raise HTTPException(
                status.HTTP_404_NOT_FOUND,
                detail="Tâche introuvable",
            )

    return router
