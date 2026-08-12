"""Route dashboard : KPIs et métriques du tenant."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from xcore.sdk import require_permission

from ..schemas.dashboard import TaskDashboard
from .deps import task_svc


def build_dashboard_router(db, ws=None, events=None) -> APIRouter:
    router = APIRouter(tags=["tasks"])
    _r = Depends(require_permission("xtasks:tasks:read"))

    def _svc(request: Request):
        return task_svc(db, request, ws=ws, events=events)

    @router.get("/dashboard", response_model=TaskDashboard, dependencies=[_r])
    async def get_dashboard(request: Request) -> TaskDashboard:
        """
        KPIs du tenant : total, actives, en retard, complétées ce mois,
        répartition statut/priorité, heures, charge par assignee.
        """
        return await _svc(request).get_dashboard()

    return router
