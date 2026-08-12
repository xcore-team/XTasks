"""
Service d'administration d'un tenant.

Opérations privilégiées réservées à l'admin du tenant (tenant_id fixé à
l'instanciation) — aucune visibilité sur les autres tenants.

  Supervision
  ───────────
  - overview()               Métriques du tenant (statuts, retards, archivés)
  - actor_audit(actor_id)    Actions d'un utilisateur dans ce tenant

  Opérations de force (bypass workflow)
  ──────────────────────────────────────
  - force_status()           Change le statut sans valider ALLOWED_TRANSITIONS
  - bulk_reassign()          Réassigne plusieurs tâches à un nouvel utilisateur

  Archivage & nettoyage
  ──────────────────────
  - archive_completed()      Archive les tâches terminées > N jours
  - archive_batch()          Archive une liste précise de task_ids
  - restore_task()           Désarchive une tâche
  - purge_archived()         Hard-delete des tâches archivées > N jours (dry_run dispo)
  - purge_soft_deleted_comments()  Efface les commentaires soft-deletés > N jours

  Export
  ──────
  - export_tasks()           Liste plate des tâches du tenant (max 10 000)
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select, update
from sqlalchemy.orm import selectinload
from xcore.sdk import get_logger

from ..models.enums import ActivityAction, TaskStatus
from ..models.task import Task, TaskAssignee, TaskWatcher
from ..repositories.activity import TaskActivityRepository
from ..repositories.admin import AdminTaskRepository
from .notifications import PulseNotifier

logger = get_logger(__name__)

_BATCH_LIMIT = 500


class TenantAdminService:
    """Admin restreint à un seul tenant."""

    # `ws`/`events` optionnels : auparavant absents de la signature, aucune
    # méthode de ce service ne pouvait diffuser de notification WS/xpulse,
    # contrairement à TaskService — un archivage/force_status admin (ou
    # déclenché par le cron `xauth.tenant.deleted`) ne prévenait jamais les
    # utilisateurs concernés (audit xtasks Constat 3).
    def __init__(self, db, tenant_id: str, ws=None, events=None) -> None:
        self._db = db
        self.tenant_id = tenant_id
        self._ws = ws
        self._pulse = PulseNotifier(events)
        self._repo = AdminTaskRepository()
        self._activity_repo = TaskActivityRepository()

    async def _broadcast(self, event: str, data: dict) -> None:
        if not self._ws:
            return
        try:
            await self._ws.broadcast(
                channel="tasks",
                event=event,
                data={"tenant_id": self.tenant_id, **data},
            )
        except Exception:
            pass

    # ── Supervision ───────────────────────────────────────────────────────────

    async def overview(self) -> dict:
        """
        Métriques du tenant : répartition par statut, tâches en retard,
        archivées, date de la tâche la plus ancienne.
        """
        async with self._db.session() as session:
            return await self._repo.tenant_overview(session, self.tenant_id)

    async def actor_audit(self, actor_id: str) -> dict:
        """
        Résumé des actions d'un utilisateur dans ce tenant.
        Utile pour l'audit RH ou investigation interne.
        """
        async with self._db.session() as session:
            counts = await self._repo.count_activities_by_actor(
                session, actor_id, tenant_id=self.tenant_id
            )
            deleted_comments = await self._repo.count_comments_soft_deleted(
                session, tenant_id=self.tenant_id
            )
        return {
            "actor_id": actor_id,
            "tenant_id": self.tenant_id,
            "actions": counts,
            "total_actions": sum(counts.values()),
            "soft_deleted_comments": deleted_comments,
        }

    # ── Opérations de force ───────────────────────────────────────────────────

    async def force_status(
        self,
        task_id: int,
        new_status: str,
        actor_id: str,
        reason: Optional[str] = None,
    ) -> dict:
        """
        Force le statut d'une tâche sans valider les transitions autorisées.
        Réservé à l'admin tenant pour débloquer des situations exceptionnelles.
        Toujours journalisé avec la raison fournie.

        Retourne : {task_id, old_status, new_status}
        """
        async with self._db.session() as session:
            async with session.begin():
                task = await session.get(Task, task_id)
                if not task or task.tenant_id != self.tenant_id:
                    return {"error": "not_found", "task_id": task_id}

                old_status = task.status
                task.status = new_status

                if new_status == TaskStatus.COMPLETED:
                    if not task.completed_date:
                        task.completed_date = datetime.now(timezone.utc)
                    # Cohérence avec TaskService.change_status : sans ceci,
                    # une tâche pouvait finir status=completed avec un
                    # progress < 100, faussant le dashboard (audit xtasks
                    # Constat 8).
                    task.progress = 100

                session.add(task)

                await self._activity_repo.log(
                    session,
                    task_id=task_id,
                    tenant_id=self.tenant_id,
                    actor_id=actor_id,
                    action=ActivityAction.STATUS_CHANGED,
                    field="status",
                    old_value={"status": old_status},
                    new_value={"status": new_status},
                    note=f"[FORCE ADMIN] {reason or 'aucune raison fournie'}",
                )

            watcher_rows = await session.execute(
                select(TaskWatcher.user_id).where(
                    TaskWatcher.task_id == task_id,
                    TaskWatcher.tenant_id == self.tenant_id,
                )
            )
            watcher_ids = [row[0] for row in watcher_rows.all()]
            title = task.title

        logger.info(
            "[xtasks] force_status : task=%d %s→%s (tenant=%s, actor=%s)",
            task_id,
            old_status,
            new_status,
            self.tenant_id,
            actor_id,
        )
        await self._broadcast("TASK_UPDATED", {"task_id": task_id, "status": new_status})
        await self._pulse.status_changed(
            tenant_id=self.tenant_id,
            task_id=task_id,
            title=title,
            new_status=new_status,
            watcher_ids=watcher_ids,
            actor_id=actor_id,
        )
        return {
            "task_id": task_id,
            "old_status": old_status,
            "new_status": new_status,
        }

    async def bulk_reassign(
        self,
        task_ids: list[int],
        from_user_id: str,
        to_user_id: str,
        actor_id: str,
        new_role: Optional[str] = None,
    ) -> dict:
        """
        Réassigne en masse des tâches d'un utilisateur à un autre.

        Pour chaque tâche :
        - Si `from_user_id` est assignee, son entrée est mise à jour vers
          `to_user_id` (rôle conservé sauf si `new_role` est fourni).
        - Si `from_user_id` n'est pas assignee sur une tâche, elle est ignorée.

        Retourne : {reassigned: int, skipped: int, task_ids: [...]}
        """
        if len(task_ids) > _BATCH_LIMIT:
            task_ids = task_ids[:_BATCH_LIMIT]

        reassigned_ids: list[int] = []
        skipped_ids: list[int] = []

        async with self._db.session() as session:
            async with session.begin():
                for task_id in task_ids:
                    result = await session.execute(
                        select(TaskAssignee)
                        .where(TaskAssignee.task_id == task_id)
                        .where(TaskAssignee.user_id == from_user_id)
                        .where(TaskAssignee.tenant_id == self.tenant_id)
                    )
                    assignee = result.scalar_one_or_none()

                    if not assignee:
                        skipped_ids.append(task_id)
                        continue

                    assignee.user_id = to_user_id
                    if new_role is not None:
                        assignee.role = new_role
                    session.add(assignee)

                    await self._activity_repo.log(
                        session,
                        task_id=task_id,
                        tenant_id=self.tenant_id,
                        actor_id=actor_id,
                        action=ActivityAction.REASSIGNED,
                        field="assignee",
                        old_value={"user_id": from_user_id},
                        new_value={"user_id": to_user_id, "role": assignee.role},
                        note="[ADMIN] Réassignation en masse",
                    )
                    reassigned_ids.append(task_id)

        logger.info(
            "[xtasks] bulk_reassign : %d→%d tâche(s) (tenant=%s)",
            len(reassigned_ids),
            len(skipped_ids),
            self.tenant_id,
        )
        return {
            "reassigned": len(reassigned_ids),
            "skipped": len(skipped_ids),
            "reassigned_ids": reassigned_ids,
            "skipped_ids": skipped_ids,
        }

    # ── Archivage & nettoyage ─────────────────────────────────────────────────

    async def archive_completed(
        self,
        actor_id: str,
        *,
        older_than_days: int = 30,
    ) -> dict:
        """
        Archive toutes les tâches COMPLETED ou CANCELLED du tenant
        dont la completed_date est antérieure à `older_than_days` jours.

        Retourne : {archived: int, before: str}
        """
        threshold = datetime.now(timezone.utc) - timedelta(days=older_than_days)

        async with self._db.session() as session:
            async with session.begin():
                tasks = await self._repo.get_archivable(
                    session, self.tenant_id, completed_before=threshold
                )
                if not tasks:
                    return {
                        "archived": 0,
                        "tenant_id": self.tenant_id,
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
                        tenant_id=self.tenant_id,
                        actor_id=actor_id,
                        action=ActivityAction.ARCHIVED,
                        old_value={"status": task.status},
                        new_value={"is_archived": True},
                        note=f"Archivage tenant-admin — tâches > {older_than_days}j",
                    )

        logger.info(
            "[xtasks] archive_completed : %d archivée(s) (tenant=%s)",
            total,
            self.tenant_id,
        )
        # Diffusion agrégée (pas par tâche/par watcher) : un archivage en
        # masse peut porter sur des centaines de tâches, notifier chaque
        # watcher individuellement introduirait un fan-out disproportionné
        # pour une opération admin de nettoyage (audit xtasks Constat 3).
        await self._broadcast(
            "TASK_ARCHIVED", {"task_ids": [t.id for t in tasks], "count": total}
        )
        await self._pulse._notify_tenant(
            self.tenant_id,
            "task.archived_batch",
            f"{total} tâche(s) archivée(s) automatiquement.",
            count=total,
        )
        return {
            "archived": total,
            "tenant_id": self.tenant_id,
            "before": threshold.isoformat(),
        }

    async def archive_batch(
        self,
        task_ids: list[int],
        actor_id: str,
    ) -> dict:
        """
        Archive une liste précise de task_ids appartenant à ce tenant.
        Les tâches d'un autre tenant dans la liste sont ignorées.

        Retourne : {archived: int}
        """
        async with self._db.session() as session:
            async with session.begin():
                # Filtrer : seules les tâches du tenant, pas encore archivées
                result = await session.execute(
                    select(Task)
                    .where(Task.id.in_(task_ids))
                    .where(Task.tenant_id == self.tenant_id)
                    .where(Task.is_archived.is_(False))
                    .options(selectinload(Task.assignees))
                )
                tasks = list(result.scalars().all())
                if not tasks:
                    return {"archived": 0}

                valid_ids = [t.id for t in tasks]
                count = await self._repo.archive_batch(session, valid_ids, actor_id)

                for task in tasks:
                    await self._activity_repo.log(
                        session,
                        task_id=task.id,
                        tenant_id=self.tenant_id,
                        actor_id=actor_id,
                        action=ActivityAction.ARCHIVED,
                        old_value={"status": task.status},
                        new_value={"is_archived": True},
                        note="Archivage sélectif (tenant-admin)",
                    )

        await self._broadcast(
            "TASK_ARCHIVED", {"task_ids": valid_ids, "count": count}
        )
        await self._pulse._notify_tenant(
            self.tenant_id,
            "task.archived_batch",
            f"{count} tâche(s) archivée(s).",
            count=count,
        )
        return {"archived": count}

    async def restore_task(self, task_id: int, actor_id: str) -> dict:
        """
        Désarchive une tâche du tenant.
        Retourne : {restored: bool, task_id: int}
        """
        async with self._db.session() as session:
            async with session.begin():
                task = await session.get(Task, task_id)
                if not task or task.tenant_id != self.tenant_id:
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
                    tenant_id=self.tenant_id,
                    actor_id=actor_id,
                    action=ActivityAction.RESTORED,
                    new_value={"is_archived": False},
                    note="Restauration (tenant-admin)",
                )

        await self._broadcast("TASK_UPDATED", {"task_id": task_id, "restored": True})
        return {"restored": True, "task_id": task_id}

    async def purge_archived(
        self,
        actor_id: str,
        *,
        archived_older_than_days: int = 90,
        dry_run: bool = False,
    ) -> dict:
        """
        Hard-delete des tâches archivées de CE tenant dont archived_at
        est antérieur à `archived_older_than_days` jours.

        dry_run=True → compte sans supprimer.
        Retourne : {purged: int, dry_run: bool, before: str}
        """
        threshold = datetime.now(timezone.utc) - timedelta(
            days=archived_older_than_days
        )

        async with self._db.session() as session:
            async with session.begin():
                tasks = await self._repo.get_purgeable(
                    session, self.tenant_id, archived_before=threshold
                )
                count = len(tasks)

                if dry_run or count == 0:
                    return {
                        "purged": count,
                        "dry_run": dry_run,
                        "tenant_id": self.tenant_id,
                        "before": threshold.isoformat(),
                    }

                task_ids = [t.id for t in tasks]
                for task in tasks:
                    await self._activity_repo.log(
                        session,
                        task_id=task.id,
                        tenant_id=self.tenant_id,
                        actor_id=actor_id,
                        action=ActivityAction.PURGED,
                        old_value={
                            "title": task.title,
                            "status": task.status,
                            "archived_at": task.archived_at.isoformat()
                            if task.archived_at
                            else None,
                        },
                        note=f"Purge tenant-admin — archivées > {archived_older_than_days}j",
                    )

                total = 0
                for i in range(0, len(task_ids), _BATCH_LIMIT):
                    total += await self._repo.purge_batch(
                        session, task_ids[i : i + _BATCH_LIMIT]
                    )

        logger.info(
            "[xtasks] purge_archived : %d supprimée(s) (tenant=%s)",
            total,
            self.tenant_id,
        )
        return {
            "purged": total,
            "dry_run": False,
            "tenant_id": self.tenant_id,
            "before": threshold.isoformat(),
        }

    async def purge_soft_deleted_comments(
        self,
        actor_id: str,
        *,
        older_than_days: int = 180,
        dry_run: bool = False,
    ) -> dict:
        """
        Efface les commentaires soft-deletés de CE tenant
        antérieurs à `older_than_days` jours.
        """
        from sqlalchemy import delete, func

        from ..models.task import TaskComment

        threshold = datetime.now(timezone.utc) - timedelta(days=older_than_days)

        async with self._db.session() as session:
            async with session.begin():
                base_filter = (
                    TaskComment.is_deleted.is_(True),
                    TaskComment.tenant_id == self.tenant_id,
                    TaskComment.updated_at < threshold,
                )

                count = (
                    await session.execute(
                        select(func.count()).select_from(TaskComment).where(*base_filter)
                    )
                ).scalar_one()

                if dry_run or count == 0:
                    return {"purged": count, "dry_run": dry_run}

                # Suppression irréversible auparavant non journalisée et sans
                # acteur exigé — aucune trace de qui purge des commentaires,
                # ni que ça a eu lieu, contrairement à `purge_archived`/
                # `archive_completed` (audit xtasks Constat 5). Une entrée par
                # tâche affectée, même convention que les autres purges.
                affected_task_ids = (
                    await session.execute(
                        select(TaskComment.task_id).where(*base_filter).distinct()
                    )
                ).scalars().all()
                for task_id in affected_task_ids:
                    await self._activity_repo.log(
                        session,
                        task_id=task_id,
                        tenant_id=self.tenant_id,
                        actor_id=actor_id,
                        action=ActivityAction.PURGED,
                        field="comments",
                        note=f"[ADMIN] Purge commentaires soft-deletés > {older_than_days}j",
                    )

                await session.execute(delete(TaskComment).where(*base_filter))

        logger.info(
            "[xtasks] purge_soft_deleted_comments : %d supprimé(s) (tenant=%s, actor=%s)",
            count,
            self.tenant_id,
            actor_id,
        )
        return {"purged": count, "dry_run": False}

    # ── Export ────────────────────────────────────────────────────────────────

    async def export_tasks(
        self,
        *,
        status: Optional[str] = None,
        include_archived: bool = False,
        created_after: Optional[datetime] = None,
        created_before: Optional[datetime] = None,
    ) -> list[dict]:
        """
        Export plat des tâches du tenant (max 10 000 lignes).
        """
        from .admin_service import _task_to_export_dict

        async with self._db.session() as session:
            tasks = await self._repo.export_tasks(
                session,
                self.tenant_id,
                status=status,
                include_archived=include_archived,
                created_after=created_after,
                created_before=created_before,
            )
        return [_task_to_export_dict(t) for t in tasks]
