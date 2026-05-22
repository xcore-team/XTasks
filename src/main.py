"""
main.py — Plugin XCore task_manager.

Classe Plugin :
  - hérite de TrustedBase (accès services, événements, cache)
  - expose get_router() → routes FastAPI montées automatiquement par XCore
  - implémente handle() pour les appels IPC internes
  - gère le scheduler pour la détection overdue
"""

from __future__ import annotations

import logging
from fastapi import APIRouter

from xcore.sdk import TrustedBase, action, ok
from .ipc import Ipc
logger = logging.getLogger("xcore.plugin.task_manager")


class Plugin(Ipc, TrustedBase):
    """
    Plugin task_manager — gestion des tâches entreprise.

    Services requis (injectés par XCore) :
        db        → AsyncSQLAdapter  (BDD tâches)
        cache     → CacheService     (invalidation / dashboard)
        scheduler → SchedulerService (détection overdue)
    """

    def __init__(self) -> None:
        super().__init__()
        self._service = None
        self._router = None

    # ── Cycle de vie ──────────────────────────────────────────────────────────

    async def on_load(self) -> None:
        """Initialisation : création des tables, services, scheduler."""
        logger.info("[task_manager] Chargement...")

        db    = self.get_service("db")
        cache = self.get_service("cache")

        # 1. Création des tables (auto-migrate)
        await self._create_tables(db)

        # 2. Publisher d'événements
        from .services import TaskEventPublisher
        publisher = TaskEventPublisher(self.ctx.events)

        # 3. Service métier
        from .services import TaskService
        self._service = TaskService(db, cache, publisher)

        # 4. Router HTTP
        from .routes import build_router
        self._router = build_router(self._service)

        # 5. Job scheduler — détection overdue toutes les heures
        try:
            scheduler = self.get_service("scheduler")
            scheduler.add_job(
                self._service.check_and_notify_overdue,
                trigger="cron",
                job_id="task_manager_overdue_check",
                minute=0,          # toutes les heures
                replace_existing=True,
            )
            logger.info("[task_manager] Scheduler overdue enregistré")
        except KeyError:
            logger.warning("[task_manager] Scheduler non disponible — vérification overdue désactivée")

        logger.info("[task_manager] ✅ Plugin prêt")

    async def on_unload(self) -> None:
        logger.info("[task_manager] Déchargement")
        try:
            scheduler = self.get_service("scheduler")
            scheduler.remove_job("task_manager_overdue_check")
        except Exception:
            pass

    # ── Tables DB ─────────────────────────────────────────────────────────────

    async def _create_tables(self, db) -> None:
        """Crée les tables si elles n'existent pas (dev/test).
        En production, utiliser les migrations Alembic."""
        try:
            from .models import Base
            async with db.engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            logger.info("[task_manager] Tables vérifiées / créées")
        except Exception as e:
            logger.error(f"[task_manager] Erreur création tables : {e}")
            raise

    # ── Intégration XFlow ─────────────────────────────────────────────────────

    @action("xflow.integration")
    async def xflow_integration_ipc(self,payload:dict):
        """Lit le contrat d'intégration depuis le fichier JSON."""
        import json
        from pathlib import Path
        path = Path(__file__).parent.parent / "data" / "xflow_integration.json"
        try:
            with open(path, "r", encoding="utf-8") as f:
                return ok(
                    data=json.load(f)
                )
        except Exception as e:
            logger.error(f"Erreur lecture xflow_integration.json: {e}")
            return {"error": "integration_file_missing"}

    # ── Router HTTP ───────────────────────────────────────────────────────────

    def get_router(self):
        """
        Retourne le router FastAPI.
        Monté automatiquement par XCore sous /plugins/task_manager/tasks/
        """
        router = APIRouter()
        router.include_router(self._router)

        @router.get("/xflow/integration", tags=["task_manager", "xflow"])
        async def xflow_integration():
            return await self.xflow_integration_ipc()

        return router
