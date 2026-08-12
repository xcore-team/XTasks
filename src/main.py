"""Plugin xcore — gestion des tâches (xtasks)."""

from __future__ import annotations

import logging

from fastapi import APIRouter
from xcore.kernel.events import Event
from xcore.sdk import AutoDispatchMixin, TrustedBase, get_logger

from .ipc import TaskIPCCommands
from .models.base import ModelBase
from .routes import build_router
from .services.cron_service import TaskCronService

logger = get_logger("xtasks.plugin")


class Plugin(TaskIPCCommands, AutoDispatchMixin, TrustedBase):
    """
    Plugin xtasks — gestion des tâches multi-tenant.

    Cycle de vie :
      on_load  → DB, WS, tables, router, abonnements events
      on_start → enregistrement des jobs cron
      on_unload → nettoyage

    IPC exposée :
      xtasks.list          — liste paginée par tenant
      xtasks.get           — détail d'une tâche
      xtasks.create        — créer une tâche
      xtasks.update_status — changer le statut (workflow validé)
    """

    # ── Cycle de vie ──────────────────────────────────────────────────────────

    async def on_load(self) -> None:
        await super().on_load()
        self._db = self.get_service("db")
        self._ws = (
            self.get_service("ext.websocket")
            if self.ctx.has_service("ext.websocket")
            else None
        )

        await self._initialize_tables()
        await self._declare_rbac()
        self._router = build_router(self._db, self._ws, self.ctx.events)
        await self._subscribe_events()

        logger.info("[xtasks] Plugin chargé")

        scheduler = self.get_service("scheduler")
        if scheduler:
            cfg = self.ctx.config or {}
            cron = TaskCronService(
                db=self._db,
                ws=self._ws,
                events=self.ctx.events,
                reminder_hours=cfg.get("due_soon_hours", 24),
                stale_days=cfg.get("stale_days", 5),
            )
            cron.register(scheduler)
            logger.info("[xtasks] Jobs cron enregistrés")
        else:
            logger.warning(
                "[xtasks] Scheduler non disponible — jobs cron désactivés"
            )

    async def on_unload(self) -> None:
        logger.info("[xtasks] Plugin déchargé")

    # ── Router ────────────────────────────────────────────────────────────────

    def get_router(self) -> APIRouter:
        return self._router

    # ── DB ────────────────────────────────────────────────────────────────────

    async def _initialize_tables(self) -> None:
        async with self._db.engine.begin() as conn:
            await conn.run_sync(ModelBase.metadata.create_all)
        logger.info("[xtasks] Tables initialisées")

    async def _declare_rbac(self) -> None:
        rbac = (self.ctx.config or {}).get("rbac") or {}
        grants = rbac.get("grants") or []
        if not grants:
            return
        try:
            await self.ctx.events.emit(
                "rbac.declare",
                {"plugin": "xtasks", "grants": grants},
                source="xtasks",
            )
            logger.info(
                "[xtasks] rbac.declare émis (%d grant(s))", len(grants)
            )
        except Exception as exc:
            logger.warning("[xtasks] rbac.declare ignoré : %s", exc)

    # ── Events ────────────────────────────────────────────────────────────────

    async def _subscribe_events(self) -> None:
        """Abonnements aux events émis par d'autres plugins."""

        @self.ctx.events.on("xauth.tenant.deleted")
        async def _on_tenant_deleted(event: Event) -> None:
            """
            Quand un tenant est supprimé, on archive immédiatement
            toutes ses tâches pour garder une trace avant purge manuelle.
            """
            tenant_id = event.data.get("tenant_id")
            if not tenant_id:
                return
            from .services.admin_service import SuperAdminService

            svc = SuperAdminService(self._db, ws=self._ws, events=self.ctx.events)
            result = await svc.archive_completed(
                tenant_id,
                actor_id="system",
                older_than_days=0,
            )
            logger.info(
                "[xtasks] tenant supprimé %s — %d tâche(s) archivées",
                tenant_id,
                result["archived"],
            )

        @self.ctx.events.on("xtasks.task.overdue")
        async def _on_task_overdue(event: Event) -> None:
            """Relaie l'alerte retard vers xpulse pour notification push."""
            try:
                await self.ctx.ipc.call(
                    "xpulse",
                    "xpulse.notify",
                    {
                        "type": "task_overdue",
                        "tenant_id": event.data.get("tenant_id"),
                        "recipients": event.data.get("assignee_ids", []),
                        "data": event.data,
                    },
                )
            except Exception:
                # xpulse peut ne pas être chargé — non bloquant
                pass

