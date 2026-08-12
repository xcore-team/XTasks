"""
Pont xpulse pour le plugin xtasks.

Deux modes d'envoi :
  • _notify_user()    → event "ext.notification.publish"
      Canal "notification", filtré côté SSE par user_id.
      Utilisé pour alerter un utilisateur précis (assigné, assignor…).

  • _notify_tenant()  → event "ext.notification.broadcast"
      Canal "tenant-<tenant_id>", délivré à tous les membres abonnés.
      Utilisé pour les annonces à portée tenant (tâche créée, complétée…).

Tous les appels sont fire-and-forget (emit, pas IPC). Une erreur
xpulse ne doit jamais faire échouer l'opération métier.
"""

from __future__ import annotations

from typing import Any

from xcore.sdk import get_logger

logger = get_logger(__name__)


class PulseNotifier:
    """
    Wrapper léger autour du bus d'événements xcore pour envoyer
    des notifications via xpulse.

    Instancié dans TaskService et TaskCronService avec self.ctx.events.
    Si events est None (test unitaire, pas de bus) les appels sont no-op.
    """

    def __init__(self, events) -> None:
        self._events = events

    # ── Primitives ────────────────────────────────────────────────────────────

    async def _notify_user(
        self,
        user_id: str,
        event_type: str,
        text: str,
        **extra: Any,
    ) -> None:
        if not self._events or not user_id:
            return
        try:
            await self._events.emit(
                "ext.notification.publish",
                {
                    "user_id": user_id,
                    "channels": ["notification"],
                    "event_type": event_type,
                    "text": text,
                    **extra,
                },
                source="xtasks",
            )
        except Exception as exc:
            logger.warning("PulseNotifier._notify_user(%s) : %s", event_type, exc)

    async def _notify_users(
        self,
        user_ids: list[str],
        event_type: str,
        text: str,
        **extra: Any,
    ) -> None:
        for uid in user_ids:
            await self._notify_user(uid, event_type, text, **extra)

    async def _notify_tenant(
        self,
        tenant_id: str,
        event_type: str,
        text: str,
        **extra: Any,
    ) -> None:
        if not self._events or not tenant_id:
            return
        try:
            await self._events.emit(
                "ext.notification.broadcast",
                {
                    "channels": [f"tenant-{tenant_id}"],
                    "event_type": event_type,
                    "text": text,
                    "tenant_id": tenant_id,
                    **extra,
                },
                source="xtasks",
            )
        except Exception as exc:
            logger.warning("PulseNotifier._notify_tenant(%s) : %s", event_type, exc)

    # ── Événements du cycle de vie des tâches ─────────────────────────────────

    async def task_created(
        self,
        tenant_id: str,
        task_id: int,
        title: str,
        assignee_ids: list[str],
        assignor_id: str,
    ) -> None:
        meta = {"task_id": task_id, "title": title}
        # Notif personnelle pour chaque assigné
        await self._notify_users(
            assignee_ids,
            "task.assigned",
            f"Vous avez été assigné à la tâche « {title} ».",
            **meta,
        )
        # Broadcast tenant pour le feed d'activité global
        await self._notify_tenant(
            tenant_id,
            "task.created",
            f"Nouvelle tâche créée : « {title} ».",
            assignor_id=assignor_id,
            **meta,
        )

    async def task_updated(
        self,
        tenant_id: str,
        task_id: int,
        title: str,
        watcher_ids: list[str],
        actor_id: str,
        changed_fields: list[str],
    ) -> None:
        if not changed_fields:
            return
        fields_str = ", ".join(changed_fields)
        await self._notify_users(
            [uid for uid in watcher_ids if uid != actor_id],
            "task.updated",
            f"Tâche « {title} » modifiée ({fields_str}).",
            task_id=task_id,
            title=title,
            changed_fields=changed_fields,
            actor_id=actor_id,
        )

    async def due_date_changed(
        self,
        tenant_id: str,
        task_id: int,
        title: str,
        watcher_ids: list[str],
        actor_id: str,
        new_due_date: str | None,
    ) -> None:
        text = (
            f"Échéance de « {title} » déplacée au {new_due_date}."
            if new_due_date
            else f"Échéance de « {title} » supprimée."
        )
        await self._notify_users(
            [uid for uid in watcher_ids if uid != actor_id],
            "task.due_date_changed",
            text,
            task_id=task_id,
            title=title,
            new_due_date=new_due_date,
            actor_id=actor_id,
        )

    async def task_assigned(
        self,
        task_id: int,
        title: str,
        added_ids: list[str],
        removed_ids: list[str],
        actor_id: str,
    ) -> None:
        meta = {"task_id": task_id, "title": title, "actor_id": actor_id}
        await self._notify_users(
            added_ids,
            "task.assigned",
            f"Vous avez été assigné à « {title} ».",
            **meta,
        )
        await self._notify_users(
            removed_ids,
            "task.unassigned",
            f"Vous avez été retiré de « {title} ».",
            **meta,
        )

    async def status_changed(
        self,
        tenant_id: str,
        task_id: int,
        title: str,
        new_status: str,
        watcher_ids: list[str],
        actor_id: str,
    ) -> None:
        meta = {
            "task_id": task_id,
            "title": title,
            "new_status": new_status,
            "actor_id": actor_id,
        }
        await self._notify_users(
            [uid for uid in watcher_ids if uid != actor_id],
            "task.status_changed",
            f"Tâche « {title} » → {new_status}.",
            **meta,
        )
        if new_status == "completed":
            await self._notify_tenant(
                tenant_id,
                "task.completed",
                f"Tâche « {title} » terminée.",
                **meta,
            )

    async def task_deleted(
        self,
        tenant_id: str,
        task_id: int,
        title: str,
        watcher_ids: list[str],
        actor_id: str,
    ) -> None:
        await self._notify_users(
            [uid for uid in watcher_ids if uid != actor_id],
            "task.deleted",
            f"Tâche « {title} » supprimée.",
            task_id=task_id,
            title=title,
            actor_id=actor_id,
        )

    async def comment_added(
        self,
        task_id: int,
        title: str,
        comment_id: int,
        author_id: str,
        watcher_ids: list[str],
    ) -> None:
        await self._notify_users(
            [uid for uid in watcher_ids if uid != author_id],
            "task.comment",
            f"Nouveau commentaire sur « {title} ».",
            task_id=task_id,
            title=title,
            comment_id=comment_id,
            author_id=author_id,
        )

    # ── Événements cron ───────────────────────────────────────────────────────

    async def task_overdue(
        self,
        task_id: int,
        title: str,
        due_date: str,
        watcher_ids: list[str],
    ) -> None:
        await self._notify_users(
            watcher_ids,
            "task.overdue",
            f"⚠️ Tâche « {title} » en retard (due le {due_date}).",
            task_id=task_id,
            title=title,
            due_date=due_date,
        )

    async def task_due_soon(
        self,
        task_id: int,
        title: str,
        due_date: str,
        hours_remaining: int,
        watcher_ids: list[str],
    ) -> None:
        await self._notify_users(
            watcher_ids,
            "task.due_soon",
            f"⏰ Tâche « {title} » à remettre dans {hours_remaining}h ({due_date}).",
            task_id=task_id,
            title=title,
            due_date=due_date,
            hours_remaining=hours_remaining,
        )

    async def task_stale(
        self,
        task_id: int,
        title: str,
        stale_days: int,
        assignor_id: str,
    ) -> None:
        await self._notify_user(
            assignor_id,
            "task.stale",
            f"📌 Aucune activité sur « {title} » depuis {stale_days} jours.",
            task_id=task_id,
            title=title,
            stale_days=stale_days,
        )

    async def digest_ready(
        self,
        tenant_id: str,
        data: dict,
    ) -> None:
        await self._notify_tenant(
            tenant_id,
            "task.digest",
            "Votre résumé quotidien des tâches est disponible.",
            **data,
        )
