"""Repository pour les opérations d'administration cross-tenant."""

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import delete, distinct, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..models.enums import TaskStatus
from ..models.task import Task, TaskActivity, TaskComment


class AdminTaskRepository:
    """
    Requêtes cross-tenant réservées au super admin.
    Aucune contrainte tenant_id automatique — le filtre est explicite
    ou absent selon l'opération.
    """

    # ── Vision globale ────────────────────────────────────────────────────────

    async def global_counts(self, session: AsyncSession) -> dict:
        """Volumes globaux : tâches, tenants actifs, archivées."""
        total = (
            await session.execute(select(func.count()).select_from(Task))
        ).scalar_one()

        archived = (
            await session.execute(
                select(func.count()).select_from(Task).where(Task.is_archived.is_(True))
            )
        ).scalar_one()

        active_tenants = (
            await session.execute(
                select(func.count(distinct(Task.tenant_id)))
                .select_from(Task)
                .where(Task.is_archived.is_(False))
            )
        ).scalar_one()

        by_status = (
            await session.execute(
                select(Task.status, func.count().label("n"))
                .where(Task.is_archived.is_(False))
                .group_by(Task.status)
            )
        ).all()

        return {
            "total_tasks": total,
            "archived_tasks": archived,
            "active_tenants": active_tenants,
            "by_status": {row.status: row.n for row in by_status},
        }

    async def tenant_overview(self, session: AsyncSession, tenant_id: str) -> dict:
        """Vue détaillée d'un tenant : volumes, statuts, archivage."""
        by_status = (
            await session.execute(
                select(Task.status, func.count().label("n"))
                .where(Task.tenant_id == tenant_id)
                .where(Task.is_archived.is_(False))
                .group_by(Task.status)
            )
        ).all()

        archived = (
            await session.execute(
                select(func.count())
                .select_from(Task)
                .where(Task.tenant_id == tenant_id)
                .where(Task.is_archived.is_(True))
            )
        ).scalar_one()

        now = datetime.now(timezone.utc)
        overdue = (
            await session.execute(
                select(func.count())
                .select_from(Task)
                .where(Task.tenant_id == tenant_id)
                .where(Task.is_archived.is_(False))
                .where(Task.due_date < now)
                .where(Task.status.notin_([TaskStatus.COMPLETED, TaskStatus.CANCELLED]))
            )
        ).scalar_one()

        oldest = (
            await session.execute(
                select(Task.created_at)
                .where(Task.tenant_id == tenant_id)
                .order_by(Task.created_at)
                .limit(1)
            )
        ).scalar_one_or_none()

        return {
            "tenant_id": tenant_id,
            "by_status": {row.status: row.n for row in by_status},
            "archived": archived,
            "overdue": overdue,
            "oldest_task_at": oldest.isoformat() if oldest else None,
        }

    async def list_tenants_summary(self, session: AsyncSession) -> list[dict]:
        """Résumé par tenant : nb tâches actives, en retard, archivées."""
        now = datetime.now(timezone.utc)

        active = (
            await session.execute(
                select(Task.tenant_id, func.count().label("active"))
                .where(Task.is_archived.is_(False))
                .group_by(Task.tenant_id)
            )
        ).all()

        overdue = (
            await session.execute(
                select(Task.tenant_id, func.count().label("overdue"))
                .where(Task.is_archived.is_(False))
                .where(Task.due_date < now)
                .where(Task.status.notin_([TaskStatus.COMPLETED, TaskStatus.CANCELLED]))
                .group_by(Task.tenant_id)
            )
        ).all()

        archived = (
            await session.execute(
                select(Task.tenant_id, func.count().label("archived"))
                .where(Task.is_archived.is_(True))
                .group_by(Task.tenant_id)
            )
        ).all()

        overdue_map = {r.tenant_id: r.overdue for r in overdue}
        archived_map = {r.tenant_id: r.archived for r in archived}

        return [
            {
                "tenant_id": r.tenant_id,
                "active_tasks": r.active,
                "overdue_tasks": overdue_map.get(r.tenant_id, 0),
                "archived_tasks": archived_map.get(r.tenant_id, 0),
            }
            for r in active
        ]

    # ── Archivage ─────────────────────────────────────────────────────────────

    async def get_archivable(
        self,
        session: AsyncSession,
        tenant_id: str,
        completed_before: datetime,
    ) -> list[Task]:
        """
        Tâches éligibles à l'archivage :
        - status COMPLETED ou CANCELLED
        - completed_date antérieure à `completed_before`
        - pas encore archivées
        """
        result = await session.execute(
            select(Task)
            .where(Task.tenant_id == tenant_id)
            .where(Task.is_archived.is_(False))
            .where(Task.status.in_([TaskStatus.COMPLETED, TaskStatus.CANCELLED]))
            .where(Task.completed_date < completed_before)
            .options(selectinload(Task.assignees))
            .order_by(Task.completed_date)
        )
        return list(result.scalars().all())

    async def archive_batch(
        self,
        session: AsyncSession,
        task_ids: list[int],
        actor_id: str,
    ) -> int:
        """
        Marque une liste de tâches comme archivées en une seule requête.
        Retourne le nombre de lignes mises à jour.
        """
        now = datetime.now(timezone.utc)
        result = await session.execute(
            update(Task)
            .where(Task.id.in_(task_ids))
            .values(
                is_archived=True,
                archived_at=now,
                archived_by=actor_id,
            )
        )
        await session.flush()
        return result.rowcount

    async def get_purgeable(
        self,
        session: AsyncSession,
        tenant_id: str,
        archived_before: datetime,
    ) -> list[Task]:
        """
        Tâches archivées dont archived_at est antérieur à `archived_before`.
        Candidates à la suppression définitive.
        """
        result = await session.execute(
            select(Task)
            .where(Task.tenant_id == tenant_id)
            .where(Task.is_archived.is_(True))
            .where(Task.archived_at < archived_before)
            .order_by(Task.archived_at)
        )
        return list(result.scalars().all())

    async def purge_batch(
        self,
        session: AsyncSession,
        task_ids: list[int],
    ) -> int:
        """
        Suppression définitive (hard delete) d'une liste de tâches archivées.
        Le CASCADE supprime les commentaires, activités et watchers associés.
        Retourne le nombre de lignes supprimées.
        """
        result = await session.execute(delete(Task).where(Task.id.in_(task_ids)))
        await session.flush()
        return result.rowcount

    # ── Export ────────────────────────────────────────────────────────────────

    async def export_tasks(
        self,
        session: AsyncSession,
        tenant_id: str,
        *,
        status: Optional[str] = None,
        include_archived: bool = False,
        created_after: Optional[datetime] = None,
        created_before: Optional[datetime] = None,
    ) -> list[Task]:
        """
        Charge toutes les tâches d'un tenant pour export (sans pagination).
        Limité à 10 000 lignes pour protéger la mémoire.
        """
        stmt = (
            select(Task)
            .where(Task.tenant_id == tenant_id)
            .options(selectinload(Task.assignees))
        )
        if not include_archived:
            stmt = stmt.where(Task.is_archived.is_(False))
        if status:
            stmt = stmt.where(Task.status == status)
        if created_after:
            stmt = stmt.where(Task.created_at >= created_after)
        if created_before:
            stmt = stmt.where(Task.created_at <= created_before)

        stmt = stmt.order_by(Task.created_at).limit(10_000)
        result = await session.execute(stmt)
        return list(result.scalars().all())

    # ── Audit cross-tenant ────────────────────────────────────────────────────

    async def count_activities_by_actor(
        self,
        session: AsyncSession,
        actor_id: str,
        tenant_id: Optional[str] = None,
    ) -> dict:
        """
        Nombre d'actions par type pour un acteur donné.
        Utile pour l'audit RH ou sécurité.
        """
        stmt = (
            select(TaskActivity.action, func.count().label("n"))
            .where(TaskActivity.actor_id == actor_id)
            .group_by(TaskActivity.action)
        )
        if tenant_id:
            stmt = stmt.where(TaskActivity.tenant_id == tenant_id)

        result = await session.execute(stmt)
        return {row.action: row.n for row in result.all()}

    async def count_comments_soft_deleted(
        self,
        session: AsyncSession,
        tenant_id: Optional[str] = None,
    ) -> int:
        """Nombre de commentaires soft-deletés (audit intégrité données)."""
        stmt = (
            select(func.count())
            .select_from(TaskComment)
            .where(TaskComment.is_deleted.is_(True))
        )
        if tenant_id:
            stmt = stmt.where(TaskComment.tenant_id == tenant_id)
        return (await session.execute(stmt)).scalar_one()
