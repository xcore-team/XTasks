"""
Routes super-admin (cross-tenant).

Préfixe  : /xtasks/super-admin
Permission : admin:*
"""

from __future__ import annotations

from typing import Annotated, Optional

from fastapi import APIRouter, Depends
from xcore.sdk import require_permission

from ..schemas.query import (
    ArchiveQuery,
    ExportQuery,
    PurgeCommentsQuery,
    PurgeQuery,
)
from .deps import actor_dep, super_admin_svc

_perm = require_permission("admin:*")


def build_super_admin_router(db, ws=None, events=None) -> APIRouter:
    router = APIRouter(
        prefix="/super-admin",
        tags=["tasks-super-admin"],
        dependencies=[Depends(_perm)],
    )

    def _svc():
        return super_admin_svc(db, ws=ws, events=events)

    # ── Vision globale ──────────────────────────────────────────────────────

    @router.get("/stats")
    async def global_stats() -> dict:
        """KPIs agrégés tous tenants."""
        return await _svc().global_stats()

    @router.get("/tenants")
    async def list_tenants_summary() -> list[dict]:
        """Vue par tenant triée par retards décroissants."""
        return await _svc().list_tenants_summary()

    @router.get("/tenants/{tenant_id}")
    async def tenant_overview(tenant_id: str) -> dict:
        """Vue détaillée d'un tenant."""
        return await _svc().tenant_overview(tenant_id)

    # ── Opérations cross-tenant ──────────────────────────────────────────────

    @router.post("/tenants/{tenant_id}/archive/completed")
    async def archive_completed(
        tenant_id: str,
        q: Annotated[ArchiveQuery, Depends()],
        actor: str = Depends(actor_dep),
    ) -> dict:
        """Archive les tâches terminées d'un tenant > N jours."""
        return await _svc().archive_completed(
            tenant_id, actor, older_than_days=q.older_than_days
        )

    @router.post("/tenants/{tenant_id}/archive/{task_id}/restore")
    async def restore_task(
        tenant_id: str,
        task_id: int,
        actor: str = Depends(actor_dep),
    ) -> dict:
        """Désarchive une tâche dans n'importe quel tenant."""
        return await _svc().restore_task(task_id, tenant_id, actor)

    @router.delete("/tenants/{tenant_id}/purge/archived")
    async def purge_archived(
        tenant_id: str,
        q: Annotated[PurgeQuery, Depends()],
        actor: str = Depends(actor_dep),
    ) -> dict:
        """Hard-delete des archivées d'un tenant > N jours."""
        return await _svc().purge_archived(
            tenant_id,
            actor,
            archived_older_than_days=q.archived_older_than_days,
            dry_run=q.dry_run,
        )

    @router.delete("/purge/archived/all")
    async def purge_all_tenants_archived(
        q: Annotated[PurgeQuery, Depends()],
        actor: str = Depends(actor_dep),
    ) -> dict:
        """Purge les archivées de TOUS les tenants."""
        return await _svc().purge_all_tenants_archived(
            actor,
            archived_older_than_days=q.archived_older_than_days,
            dry_run=q.dry_run,
        )

    @router.delete("/purge/comments")
    async def purge_soft_deleted_comments(
        q: Annotated[PurgeCommentsQuery, Depends()],
        actor: str = Depends(actor_dep),
        tenant_id: Optional[str] = None,
    ) -> dict:
        """Efface les commentaires soft-deletés (tenantId=None → tous)."""
        return await _svc().purge_soft_deleted_comments(
            actor,
            tenant_id=tenant_id,
            older_than_days=q.older_than_days,
            dry_run=q.dry_run,
        )

    # ── Export & audit ───────────────────────────────────────────────────────

    @router.get("/tenants/{tenant_id}/export")
    async def export_tasks(
        tenant_id: str,
        q: Annotated[ExportQuery, Depends()],
    ) -> list[dict]:
        """Export plat des tâches d'un tenant (max 10 000)."""
        return await _svc().export_tasks(
            tenant_id,
            status=q.status,
            include_archived=q.include_archived,
            created_after=q.created_after,
            created_before=q.created_before,
        )

    @router.get("/audit/{actor_id}")
    async def actor_audit(
        actor_id: str,
        tenant_id: Optional[str] = None,
    ) -> dict:
        """Actions d'un acteur (tenantId=None → tous tenants)."""
        return await _svc().actor_audit(actor_id, tenant_id=tenant_id)

    return router
