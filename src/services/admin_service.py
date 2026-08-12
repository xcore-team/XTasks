"""
Service super-admin (cross-tenant).

Opérations réservées à la plateforme — aucune contrainte de tenant.

  Vision globale
  ─────────────
  - global_stats()          KPIs agrégés tous tenants
  - list_tenants_summary()  Vue par tenant : actif / retard / archivé
  - tenant_overview()       Détail complet d'un tenant quelconque

  Opérations cross-tenant
  ───────────────────────
  - archive_completed()     Archive les tâches terminées d'un tenant > N jours
  - restore_task()          Désarchive une tâche dans n'importe quel tenant
  - purge_archived()        Hard-delete des archivées > N jours (dry_run dispo)
  - purge_soft_deleted_comments()  Efface les soft-deletés, tous tenants ou un seul
  - export_tasks()          Export plat d'un tenant (max 10 000)
  - actor_audit()           Actions d'un acteur, tous tenants ou un seul

Pour les opérations restreintes à un tenant précis, voir TenantAdminService.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from xcore.sdk import get_logger

from ..models.enums import ActivityAction
from ..models.task import Task, TaskWatcher
from ..repositories.activity import TaskActivityRepository
from ..repositories.admin import AdminTaskRepository
from .notifications import PulseNotifier

logger = get_logger(__name__)

_BATCH_LIMIT = 500


class SuperAdminService:
    """Admin plateforme — accès illimité cross-tenant."""

    # `ws`/`events` optionnels — même correctif que TenantAdminService : sans
    # eux, aucune opération super-admin (ni le cron `_on_tenant_deleted` qui
    # utilise ce service) ne pouvait notifier les utilisateurs concernés
    # (audit xtasks Constat 3).
    def __init__(self, db, ws=None, events=None) -> None:
        self._db = db
        self._ws = ws
        self._pulse = PulseNotifier(events)
        self._repo = AdminTaskRepository()
        self._activity_repo = TaskActivityRepository()

    async def _broadcast(self, tenant_id: str, event: str, data: dict) -> None:
        if not self._ws:
            return
        try:
            await self._ws.broadcast(
                channel="tasks", event=event, data={"tenant_id": tenant_id, **data}
            )
        except Exception:
            pass

    # ── Vision globale ────────────────────────────────────────────────────────

    async def global_stats(self) -> dict:
        """
        KPIs agrégés tous tenants confondus.

        Retourne :
          total_tasks, archived_tasks, active_tenants,
          by_status {status: count}
        """
        async with self._db.session() as session:
            return await self._repo.global_counts(session)

    async def list_tenants_summary(self) -> list[dict]:
        """
        Liste tous les tenants avec leurs métriques clés.
        Triée par nombre de tâches en retard décroissant.

        Retourne : [{tenant_id, active_tasks, overdue_tasks, archived_tasks}]
        """
        async with self._db.session() as session:
            rows = await self._repo.list_tenants_summary(session)
        return sorted(rows, key=lambda r: r["overdue_tasks"], reverse=True)

    async def tenant_overview(self, tenant_id: str) -> dict:
        """
        Vue détaillée d'un tenant : répartition par statut, retards,
        archivés, date de la tâche la plus ancienne.
        """
        async with self._db.session() as session:
            return await self._repo.tenant_overview(session, tenant_id)

    # ── Opérations cross-tenant ───────────────────────────────────────────────

    async def archive_completed(
        self,
        tenant_id: str,
        actor_id: str,
        *,
        older_than_days: int = 30,
    ) -> dict:
        """
        Archive les tâches COMPLETED/CANCELLED d'un tenant
        dont la completed_date est antérieure à `older_than_days` jours.

        Retourne : {archived: int, tenant_id: str, before: str}
        """
        threshold = datetime.now(timezone.utc) - timedelta(days=older_than_days)

        async with self._db.session() as session:
            async with session.begin():
                tasks = await self._repo.get_archivable(
                    session, tenant_id, completed_before=threshold
                )
                if not tasks:
                    return {
                        "archived": 0,
                        "tenant_id": tenant_id,
                        "before": threshold.isoformat(),
                    }

                total = 0
                for i in range(0, len(tasks), _BATCH_LIMIT):
                    batch_ids = [t.id for t in tasks[i : i + _BATCH_LIMIT]]
                    total += await self._repo.archive_batch(
                        session, batch_ids, actor_id
                    )

                for task in tasks:
                    await self._activity_repo.log(
                        session,
                        task_id=task.id,
                        tenant_id=tenant_id,
                        actor_id=actor_id,
                        action=ActivityAction.ARCHIVED,
                        old_value={"status": task.status},
                        new_value={"is_archived": True},
                        note=f"[SUPER-ADMIN] Archivage — tâches > {older_than_days}j",
                    )

        logger.info(
            "[xtasks] super archive_completed : %d (tenant=%s)", total, tenant_id
        )
        await self._broadcast(
            tenant_id, "TASK_ARCHIVED", {"task_ids": [t.id for t in tasks], "count": total}
        )
        await self._pulse._notify_tenant(
            tenant_id,
            "task.archived_batch",
            f"{total} tâche(s) archivée(s) automatiquement.",
            count=total,
        )
        return {
            "archived": total,
            "tenant_id": tenant_id,
            "before": threshold.isoformat(),
        }

    async def restore_task(
        self,
        task_id: int,
        tenant_id: str,
        actor_id: str,
    ) -> dict:
        """Désarchive une tâche dans n'importe quel tenant."""
        async with self._db.session() as session:
            async with session.begin():
                task = await session.get(Task, task_id)
                if not task or task.tenant_id != tenant_id:
                    return {
                        "restored": False,
                        "task_id": task_id,
                        "reason": "not_found",
                    }
                if not task.is_archived:
                    return {
                        "restored": False,
                        "task_id": task_id,
                        "reason": "not_archived",
                    }

                task.is_archived = False
                task.archived_at = None
                task.archived_by = None
                session.add(task)

                await self._activity_repo.log(
                    session,
                    task_id=task_id,
                    tenant_id=tenant_id,
                    actor_id=actor_id,
                    action=ActivityAction.RESTORED,
                    new_value={"is_archived": False},
                    note="[SUPER-ADMIN] Restauration",
                )

        await self._broadcast(tenant_id, "TASK_UPDATED", {"task_id": task_id, "restored": True})
        return {"restored": True, "task_id": task_id}

    async def purge_archived(
        self,
        tenant_id: str,
        actor_id: str,
        *,
        archived_older_than_days: int = 90,
        dry_run: bool = False,
    ) -> dict:
        """
        Hard-delete des tâches archivées d'un tenant dont archived_at
        est antérieur à `archived_older_than_days` jours.

        dry_run=True → compte sans supprimer.
        Retourne : {purged: int, dry_run: bool, tenant_id: str, before: str}
        """
        threshold = datetime.now(timezone.utc) - timedelta(
            days=archived_older_than_days
        )

        async with self._db.session() as session:
            async with session.begin():
                tasks = await self._repo.get_purgeable(
                    session, tenant_id, archived_before=threshold
                )
                count = len(tasks)

                if dry_run or count == 0:
                    return {
                        "purged": count,
                        "dry_run": dry_run,
                        "tenant_id": tenant_id,
                        "before": threshold.isoformat(),
                    }

                task_ids = [t.id for t in tasks]
                for task in tasks:
                    await self._activity_repo.log(
                        session,
                        task_id=task.id,
                        tenant_id=tenant_id,
                        actor_id=actor_id,
                        action=ActivityAction.PURGED,
                        old_value={
                            "title": task.title,
                            "status": task.status,
                            "archived_at": task.archived_at.isoformat()
                            if task.archived_at
                            else None,
                        },
                        note=f"[SUPER-ADMIN] Purge — archivées > {archived_older_than_days}j",
                    )

                total = 0
                for i in range(0, len(task_ids), _BATCH_LIMIT):
                    total += await self._repo.purge_batch(
                        session, task_ids[i : i + _BATCH_LIMIT]
                    )

        logger.info("[xtasks] super purge_archived : %d (tenant=%s)", total, tenant_id)
        return {
            "purged": total,
            "dry_run": False,
            "tenant_id": tenant_id,
            "before": threshold.isoformat(),
        }

    async def purge_all_tenants_archived(
        self,
        actor_id: str,
        *,
        archived_older_than_days: int = 90,
        dry_run: bool = False,
    ) -> dict:
        """
        Purge les tâches archivées de TOUS les tenants en une seule opération.
        dry_run=True → compte par tenant sans supprimer.

        Retourne : {total_purged: int, by_tenant: {tenant_id: int}, dry_run: bool}
        """
        async with self._db.session() as session:
            from sqlalchemy import distinct, select

            from ..models.task import Task as _Task

            tenants = [
                row[0]
                for row in (
                    await session.execute(
                        select(distinct(_Task.tenant_id)).select_from(_Task)
                    )
                ).all()
            ]

        by_tenant: dict[str, int] = {}
        for tenant_id in tenants:
            result = await self.purge_archived(
                tenant_id,
                actor_id,
                archived_older_than_days=archived_older_than_days,
                dry_run=dry_run,
            )
            by_tenant[tenant_id] = result["purged"]

        total = sum(by_tenant.values())
        logger.info(
            "[xtasks] purge_all_tenants_archived : %d total (dry_run=%s)",
            total,
            dry_run,
        )
        return {"total_purged": total, "by_tenant": by_tenant, "dry_run": dry_run}

    async def purge_soft_deleted_comments(
        self,
        actor_id: str,
        *,
        tenant_id: Optional[str] = None,
        older_than_days: int = 180,
        dry_run: bool = False,
    ) -> dict:
        """
        Efface les commentaires soft-deletés.
        tenant_id=None → tous les tenants.

        Retourne : {purged: int, dry_run: bool}
        """
        from sqlalchemy import delete, func, select

        from ..models.task import TaskComment

        threshold = datetime.now(timezone.utc) - timedelta(days=older_than_days)

        async with self._db.session() as session:
            async with session.begin():
                count_q = (
                    select(func.count())
                    .select_from(TaskComment)
                    .where(TaskComment.is_deleted.is_(True))
                    .where(TaskComment.updated_at < threshold)
                )
                if tenant_id:
                    count_q = count_q.where(TaskComment.tenant_id == tenant_id)
                count = (await session.execute(count_q)).scalar_one()

                if dry_run or count == 0:
                    return {"purged": count, "dry_run": dry_run}

                # Suppression irréversible auparavant non journalisée et sans
                # acteur exigé (audit xtasks Constat 5) — une entrée par
                # (tenant, tâche) affectée, même convention que TenantAdminService.
                affected_q = select(
                    TaskComment.tenant_id, TaskComment.task_id
                ).where(
                    TaskComment.is_deleted.is_(True),
                    TaskComment.updated_at < threshold,
                ).distinct()
                if tenant_id:
                    affected_q = affected_q.where(TaskComment.tenant_id == tenant_id)
                affected = (await session.execute(affected_q)).all()
                for row_tenant_id, task_id in affected:
                    await self._activity_repo.log(
                        session,
                        task_id=task_id,
                        tenant_id=row_tenant_id,
                        actor_id=actor_id,
                        action=ActivityAction.PURGED,
                        field="comments",
                        note=f"[SUPER-ADMIN] Purge commentaires soft-deletés > {older_than_days}j",
                    )

                del_q = (
                    delete(TaskComment)
                    .where(TaskComment.is_deleted.is_(True))
                    .where(TaskComment.updated_at < threshold)
                )
                if tenant_id:
                    del_q = del_q.where(TaskComment.tenant_id == tenant_id)
                await session.execute(del_q)

        logger.info(
            "[xtasks] purge_soft_deleted_comments : %d supprimé(s) (actor=%s)",
            count,
            actor_id,
        )
        return {"purged": count, "dry_run": False}

    async def export_tasks(
        self,
        tenant_id: str,
        *,
        status: Optional[str] = None,
        include_archived: bool = False,
        created_after: Optional[datetime] = None,
        created_before: Optional[datetime] = None,
    ) -> list[dict]:
        """Export plat des tâches d'un tenant (max 10 000)."""
        async with self._db.session() as session:
            tasks = await self._repo.export_tasks(
                session,
                tenant_id,
                status=status,
                include_archived=include_archived,
                created_after=created_after,
                created_before=created_before,
            )
        return [_task_to_export_dict(t) for t in tasks]

    async def actor_audit(
        self,
        actor_id: str,
        tenant_id: Optional[str] = None,
    ) -> dict:
        """
        Résumé des actions d'un utilisateur.
        tenant_id=None → tous les tenants (vision super-admin).
        """
        async with self._db.session() as session:
            counts = await self._repo.count_activities_by_actor(
                session, actor_id, tenant_id=tenant_id
            )
            deleted_comments = await self._repo.count_comments_soft_deleted(
                session, tenant_id=tenant_id
            )
        return {
            "actor_id": actor_id,
            "tenant_id": tenant_id,
            "actions": counts,
            "total_actions": sum(counts.values()),
            "soft_deleted_comments": deleted_comments,
        }


# ── Helper export (partagé avec TenantAdminService) ───────────────────────────


def _task_to_export_dict(task: Task) -> dict:
    return {
        "id": task.id,
        "tenant_id": task.tenant_id,
        "title": task.title,
        "description": task.description,
        "type": task.type,
        "category": task.category,
        "tags": task.tags,
        "project_id": task.project_id,
        "branch_id": task.branch_id,
        "related_module": task.related_module,
        "parent_task_id": task.parent_task_id,
        "assignees": [{"user_id": a.user_id, "role": a.role} for a in task.assignees],
        "assignor_id": task.assignor_id,
        "status": task.status,
        "priority": task.priority,
        "start_date": task.start_date.isoformat() if task.start_date else None,
        "due_date": task.due_date.isoformat() if task.due_date else None,
        "completed_date": task.completed_date.isoformat()
        if task.completed_date
        else None,
        "estimated_hours": task.estimated_hours,
        "spent_hours": task.spent_hours,
        "progress": task.progress,
        "is_archived": task.is_archived,
        "archived_at": task.archived_at.isoformat() if task.archived_at else None,
        "archived_by": task.archived_by,
        "created_at": task.created_at.isoformat(),
        "updated_at": task.updated_at.isoformat(),
    }


# Alias pour compatibilité avec l'ancien nom (sera supprimé après migration)
AdminTaskService = SuperAdminService
