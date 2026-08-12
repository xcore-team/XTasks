"""
Service cron du plugin tasks.

Jobs planifiés (enregistrés dans Plugin.on_start via le scheduler xcore) :

  - sweep_overdue       [toutes les heures]
      Détecte les tâches dont la due_date est dépassée et le statut
      est toujours actif. Notifie les watchers et les enregistre
      dans task_activities (actor_id="system").

  - sweep_due_soon      [toutes les heures]
      Notifie les watchers des tâches dont la due_date approche
      dans les prochaines 24h (configurable via REMINDER_HOURS).

  - sweep_stale         [quotidien]
      Détecte les tâches en statut IN_PROGRESS ou BLOCKED sans
      aucune activité depuis N jours (configurable via STALE_DAYS).
      Notifie l'assignor pour action.

  - daily_digest        [quotidien]
      Construit un résumé par tenant : tâches en retard, bloquées,
      complétées hier. Émet un event "xtasks.digest.ready" pour que
      xpulse ou un autre plugin envoie les emails/notifications.

Usage dans Plugin.on_start :

    scheduler = self.get_service("scheduler")
    cron = TaskCronService(db=self.db, ws=self.ws, events=self.ctx.events)
    cron.register(scheduler)
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from xcore.sdk import get_logger

from ..models.enums import ActivityAction, TaskStatus
from ..repositories.activity import TaskActivityRepository
from ..repositories.task import TaskRepository
from .notifications import PulseNotifier

logger = get_logger(__name__)

# ── Constantes (surchargeables via plugin config) ─────────────────────────────

REMINDER_HOURS: int = 24  # Notifier X heures avant la due_date
STALE_DAYS: int = 5  # Tâche inactive depuis X jours = stale
SYSTEM_ACTOR: str = "system"


class TaskCronService:
    """
    Orchestre les jobs planifiés du plugin tasks.
    Instancié une fois dans Plugin.on_start, puis enregistré sur le scheduler.
    reminder_hours / stale_days sont lus depuis plugin.yaml via ctx.config.
    """

    def __init__(
        self,
        db,
        ws=None,
        events=None,
        reminder_hours: int = REMINDER_HOURS,
        stale_days: int = STALE_DAYS,
    ) -> None:
        self._db = db
        self._ws = ws
        self._events = events
        self._reminder_hours = reminder_hours
        self._stale_days = stale_days
        self._task_repo = TaskRepository()
        self._activity_repo = TaskActivityRepository()
        self._pulse = PulseNotifier(events)

    def register(self, scheduler) -> None:
        """Enregistre tous les jobs sur le scheduler xcore."""

        @scheduler.interval(hours=1)
        async def sweep_overdue():
            await self.sweep_overdue()

        @scheduler.interval(hours=1)
        async def sweep_due_soon():
            await self.sweep_due_soon(reminder_hours=self._reminder_hours)

        @scheduler.interval(hours=24)
        async def sweep_stale():
            await self.sweep_stale(stale_days=self._stale_days)

        @scheduler.interval(hours=24)
        async def daily_digest():
            await self.daily_digest()

        logger.info("[xtasks] Jobs cron enregistrés (overdue, due_soon, stale, digest)")

    # ── Jobs ─────────────────────────────────────────────────────────────────

    async def sweep_overdue(self) -> list[int]:
        """
        Détecte toutes les tâches actives dont la due_date est dépassée.

        Pour chaque tâche :
          - Enregistre une activité "system" (action=FIELD_UPDATED, field=overdue)
            si elle n'a pas déjà été signalée aujourd'hui (évite les doublons).
          - Diffuse un event "xtasks.task.overdue" pour les notifications.
          - Broadcast WS TASK_OVERDUE sur le canal tasks.

        Retourne la liste des task_id traités.
        """
        now = datetime.now(timezone.utc)
        processed: list[int] = []

        async with self._db.session() as session:
            async with session.begin():
                overdue_tasks = await self._task_repo.get_all_overdue(session)

                for task in overdue_tasks:
                    already_flagged = await self._already_flagged_today(
                        session, task.id, task.tenant_id, "overdue", now
                    )
                    if already_flagged:
                        continue

                    await self._activity_repo.log(
                        session,
                        task_id=task.id,
                        tenant_id=task.tenant_id,
                        actor_id=SYSTEM_ACTOR,
                        action=ActivityAction.FIELD_UPDATED,
                        field="overdue",
                        old_value=None,
                        new_value={
                            "due_date": task.due_date.isoformat()
                            if task.due_date
                            else None,
                            "detected_at": now.isoformat(),
                        },
                        note="Tâche en retard détectée par sweep",
                    )

                    due_str = (
                        task.due_date.isoformat() if task.due_date else ""
                    )
                    watcher_ids = [w.user_id for w in task.watchers]
                    await self._emit_event(
                        "xtasks.task.overdue",
                        {
                            "task_id": task.id,
                            "tenant_id": task.tenant_id,
                            "title": task.title,
                            "due_date": due_str,
                            "assignor_id": task.assignor_id,
                            "assignee_ids": [a.user_id for a in task.assignees],
                        },
                    )
                    await self._broadcast(
                        task.tenant_id,
                        "TASK_OVERDUE",
                        {"task_id": task.id, "due_date": due_str},
                    )
                    await self._pulse.task_overdue(
                        task_id=task.id,
                        title=task.title,
                        due_date=due_str,
                        watcher_ids=watcher_ids,
                    )
                    processed.append(task.id)

        if processed:
            logger.info(
                "[xtasks] sweep_overdue : %d tâche(s) en retard", len(processed)
            )
        return processed

    async def sweep_due_soon(
        self,
        reminder_hours: int = REMINDER_HOURS,
    ) -> list[int]:
        """
        Détecte les tâches actives dont la due_date tombe dans la prochaine
        fenêtre de `reminder_hours` heures.

        Émet "xtasks.task.due_soon" pour chaque tâche concernée.
        Retourne la liste des task_id notifiés.
        """
        now = datetime.now(timezone.utc)
        horizon = now + timedelta(hours=reminder_hours)
        processed: list[int] = []

        async with self._db.session() as session:
            async with session.begin():
                tasks = await self._task_repo.get_due_between(
                    session, after=now, before=horizon
                )
                for task in tasks:
                    already_flagged = await self._already_flagged_today(
                        session, task.id, task.tenant_id, "due_soon", now
                    )
                    if already_flagged:
                        continue

                    await self._activity_repo.log(
                        session,
                        task_id=task.id,
                        tenant_id=task.tenant_id,
                        actor_id=SYSTEM_ACTOR,
                        action=ActivityAction.FIELD_UPDATED,
                        field="due_soon",
                        new_value={
                            "due_date": task.due_date.isoformat()
                            if task.due_date
                            else None,
                            "hours_remaining": reminder_hours,
                        },
                        note=f"Rappel : due dans {reminder_hours}h",
                    )

                    due_str = (
                        task.due_date.isoformat() if task.due_date else ""
                    )
                    watcher_ids = [w.user_id for w in task.watchers]
                    await self._emit_event(
                        "xtasks.task.due_soon",
                        {
                            "task_id": task.id,
                            "tenant_id": task.tenant_id,
                            "title": task.title,
                            "due_date": due_str,
                            "hours_remaining": reminder_hours,
                            "assignor_id": task.assignor_id,
                            "assignee_ids": [a.user_id for a in task.assignees],
                        },
                    )
                    await self._pulse.task_due_soon(
                        task_id=task.id,
                        title=task.title,
                        due_date=due_str,
                        hours_remaining=reminder_hours,
                        watcher_ids=watcher_ids,
                    )
                    processed.append(task.id)

        if processed:
            logger.info("[xtasks] sweep_due_soon : %d rappel(s) émis", len(processed))
        return processed

    async def sweep_stale(
        self,
        stale_days: int = STALE_DAYS,
    ) -> list[int]:
        """
        Détecte les tâches IN_PROGRESS ou BLOCKED sans aucune activité
        depuis `stale_days` jours.

        Notifie l'assignor via "xtasks.task.stale" pour qu'il relance.
        Retourne la liste des task_id signalés.
        """
        threshold = datetime.now(timezone.utc) - timedelta(days=stale_days)
        processed: list[int] = []

        async with self._db.session() as session:
            async with session.begin():
                stale_tasks = await self._task_repo.get_stale(
                    session, inactive_since=threshold
                )
                for task in stale_tasks:
                    await self._activity_repo.log(
                        session,
                        task_id=task.id,
                        tenant_id=task.tenant_id,
                        actor_id=SYSTEM_ACTOR,
                        action=ActivityAction.FIELD_UPDATED,
                        field="stale",
                        new_value={
                            "inactive_since": threshold.isoformat(),
                            "stale_days": stale_days,
                            "status": task.status,
                        },
                        note=f"Aucune activité depuis {stale_days} jours",
                    )

                    await self._emit_event(
                        "xtasks.task.stale",
                        {
                            "task_id": task.id,
                            "tenant_id": task.tenant_id,
                            "title": task.title,
                            "status": task.status,
                            "assignor_id": task.assignor_id,
                            "assignee_ids": [a.user_id for a in task.assignees],
                            "inactive_since": threshold.isoformat(),
                        },
                    )
                    await self._pulse.task_stale(
                        task_id=task.id,
                        title=task.title,
                        stale_days=stale_days,
                        assignor_id=task.assignor_id,
                    )
                    processed.append(task.id)

        if processed:
            logger.info(
                "[xtasks] sweep_stale : %d tâche(s) inactive(s)", len(processed)
            )
        return processed

    async def daily_digest(self) -> dict:
        """
        Résumé quotidien par tenant : tâches en retard, bloquées,
        complétées hier.

        Émet "xtasks.digest.ready" avec les données agrégées.
        xpulse ou un autre plugin peut écouter cet event pour envoyer
        les emails de synthèse.

        Retourne un dict tenant_id → stats.
        """
        now = datetime.now(timezone.utc)
        yesterday = now - timedelta(days=1)
        result: dict[str, dict] = {}

        async with self._db.session() as session:
            tenants = await self._task_repo.get_active_tenants(session)

            for tenant_id in tenants:
                overdue = await self._task_repo.count_overdue(session, tenant_id)
                blocked = await self._task_repo.count_by_status_for_tenant(
                    session, tenant_id, TaskStatus.BLOCKED
                )
                completed_yesterday = await self._task_repo.count_completed_since(
                    session, tenant_id, since=yesterday
                )
                in_progress = await self._task_repo.count_by_status_for_tenant(
                    session, tenant_id, TaskStatus.IN_PROGRESS
                )

                digest = {
                    "tenant_id": tenant_id,
                    "date": now.date().isoformat(),
                    "overdue": overdue,
                    "blocked": blocked,
                    "completed_yesterday": completed_yesterday,
                    "in_progress": in_progress,
                }
                result[tenant_id] = digest

                await self._emit_event("xtasks.digest.ready", digest)
                await self._pulse.digest_ready(tenant_id, digest)

        logger.info("[xtasks] daily_digest : %d tenant(s) traités", len(result))
        return result

    # ── Helpers privés ────────────────────────────────────────────────────────

    async def _already_flagged_today(
        self,
        session,
        task_id: int,
        tenant_id: str,
        field: str,
        now: datetime,
    ) -> bool:
        """
        Vérifie si une activité system pour ce champ a déjà été créée
        aujourd'hui sur cette tâche — évite les doublons lors des sweeps
        horaires.
        """
        from sqlalchemy import and_, func, select

        from ..models.task import TaskActivity

        start_of_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
        result = await session.execute(
            select(func.count())
            .select_from(TaskActivity)
            .where(
                and_(
                    TaskActivity.task_id == task_id,
                    TaskActivity.tenant_id == tenant_id,
                    TaskActivity.actor_id == SYSTEM_ACTOR,
                    TaskActivity.field == field,
                    TaskActivity.created_at >= start_of_day,
                )
            )
        )
        return result.scalar_one() > 0

    async def _emit_event(self, event: str, data: dict) -> None:
        if not self._events:
            return
        try:
            await self._events.emit(event, data, source="xtasks")
        except Exception as exc:
            logger.warning("[xtasks] Échec emit %s : %s", event, exc)

    async def _broadcast(self, tenant_id: str, event: str, data: dict) -> None:
        if not self._ws:
            return
        try:
            await self._ws.broadcast(
                channel="tasks",
                event=event,
                data={"tenant_id": tenant_id, **data},
            )
        except Exception as exc:
            logger.warning("[xtasks] Échec broadcast %s : %s", event, exc)
