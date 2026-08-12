"""
Routes administration tenant.

Préfixe  : /xtasks/admin
Permission : xtasks:admin

Toutes les opérations sont restreintes au tenant du user connecté.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from xcore.sdk import require_permission

from ..schemas.query import (
    ArchiveQuery,
    BatchArchiveBody,
    BulkReassignBody,
    ExportQuery,
    ForceStatusQuery,
    PurgeCommentsQuery,
    PurgeQuery,
)
from .deps import actor_dep, tenant_admin_svc

_perm = require_permission("xtasks:admin")


def build_admin_router(db, ws=None, events=None) -> APIRouter:
    router = APIRouter(
        prefix="/admin",
        tags=["tasks-admin"],
        dependencies=[Depends(_perm)],
    )

    def _svc(request: Request):
        return tenant_admin_svc(db, request, ws=ws, events=events)

    # ── Supervision ──────────────────────────────────────────────────────────

    @router.get("/overview")
    async def overview(request: Request) -> dict:
        """Métriques du tenant : statuts, retards, archivés."""
        return await _svc(request).overview()

    @router.get("/audit/{actor_id}")
    async def actor_audit(actor_id: str, request: Request) -> dict:
        """Actions d'un utilisateur dans ce tenant."""
        return await _svc(request).actor_audit(actor_id)

    # ── Opérations de force ──────────────────────────────────────────────────

    @router.patch("/tasks/{task_id}/force-status")
    async def force_status(
        task_id: int,
        request: Request,
        q: Annotated[ForceStatusQuery, Depends()],
        actor: str = Depends(actor_dep),
    ) -> dict:
        """Force le statut d'une tâche sans valider le workflow."""
        return await _svc(request).force_status(
            task_id, q.status, actor_id=actor, reason=q.reason
        )

    @router.post("/tasks/bulk-reassign")
    async def bulk_reassign(
        request: Request,
        body: BulkReassignBody,
        actor: str = Depends(actor_dep),
    ) -> dict:
        """Réassigne en masse des tâches d'un utilisateur à un autre."""
        return await _svc(request).bulk_reassign(
            task_ids=body.task_ids,
            from_user_id=body.from_user_id,
            to_user_id=body.to_user_id,
            actor_id=actor,
            new_role=body.new_role,
        )

    # ── Archivage ────────────────────────────────────────────────────────────

    @router.post("/archive/completed")
    async def archive_completed(
        request: Request,
        q: Annotated[ArchiveQuery, Depends()],
        actor: str = Depends(actor_dep),
    ) -> dict:
        """Archive les tâches terminées > N jours."""
        return await _svc(request).archive_completed(
            actor_id=actor, older_than_days=q.older_than_days
        )

    @router.post("/archive/batch")
    async def archive_batch(
        request: Request,
        body: BatchArchiveBody,
        actor: str = Depends(actor_dep),
    ) -> dict:
        """Archive une liste précise de tâches par id."""
        return await _svc(request).archive_batch(
            task_ids=body.task_ids, actor_id=actor
        )

    @router.post("/archive/{task_id}/restore")
    async def restore_task(
        task_id: int,
        request: Request,
        actor: str = Depends(actor_dep),
    ) -> dict:
        """Désarchive une tâche."""
        return await _svc(request).restore_task(task_id, actor_id=actor)

    @router.delete("/purge/archived")
    async def purge_archived(
        request: Request,
        q: Annotated[PurgeQuery, Depends()],
        actor: str = Depends(actor_dep),
    ) -> dict:
        """Hard-delete des archivées > N jours. dryRun=true pour simuler."""
        return await _svc(request).purge_archived(
            actor_id=actor,
            archived_older_than_days=q.archived_older_than_days,
            dry_run=q.dry_run,
        )

    @router.delete("/purge/comments")
    async def purge_soft_deleted_comments(
        request: Request,
        q: Annotated[PurgeCommentsQuery, Depends()],
        actor: str = Depends(actor_dep),
    ) -> dict:
        """Efface les commentaires soft-deletés > N jours."""
        return await _svc(request).purge_soft_deleted_comments(
            actor_id=actor, older_than_days=q.older_than_days, dry_run=q.dry_run
        )

    # ── Export ───────────────────────────────────────────────────────────────

    @router.get("/export")
    async def export_tasks(
        request: Request,
        q: Annotated[ExportQuery, Depends()],
    ) -> list[dict]:
        """Export plat des tâches du tenant (max 10 000)."""
        return await _svc(request).export_tasks(
            status=q.status,
            include_archived=q.include_archived,
            created_after=q.created_after,
            created_before=q.created_before,
        )

    return router
