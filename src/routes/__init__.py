"""
Assemble tous les routers du plugin tasks.

Usage dans Plugin.get_router() :
    from src.routes import build_router

    def get_router(self):
        r = self.RouterIn()
        r.include_router(build_router(self.db, self.ws))
        return r
"""

from fastapi import APIRouter

from .activity import build_activity_router
from .admin import build_admin_router
from .comments import build_comments_router
from .dashboard import build_dashboard_router
from .super_admin import build_super_admin_router
from .tasks import build_tasks_router


def build_router(db, ws=None, events=None) -> APIRouter:
    """
    Construit le router principal — db/ws/events injectés par closure
    dans chaque sous-router. `ws`/`events` étaient auparavant acceptés
    ici mais jamais transmis à aucun sous-routeur (`ws` mourait
    silencieusement, `events` était re-cherché — en vain — sur
    request.app.state côté deps.py) : aucune route HTTP ne pouvait donc
    diffuser de notification WS/xpulse (audit xtasks Constat 6, racine plus
    large que documentée).
    """
    root = APIRouter()
    # dashboard et admin AVANT tasks pour éviter que /{task_id} capte ces routes
    root.include_router(build_dashboard_router(db, ws, events))
    root.include_router(build_admin_router(db, ws, events))
    root.include_router(build_super_admin_router(db, ws, events))
    root.include_router(build_tasks_router(db, ws, events))
    root.include_router(build_comments_router(db, ws, events))
    root.include_router(build_activity_router(db, ws, events))
    return root


__all__ = ["build_router"]
