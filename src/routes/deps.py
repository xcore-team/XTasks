"""
Utilitaires de dépendances FastAPI pour le plugin tasks.

Pattern (même que XLicense) : db est capturé par closure dans
build_*_router(db). Les handlers créent le service directement
via _task_svc(db, request) plutôt que par Depends.

Seul actor_dep reste un vrai Depends (pas besoin de db).
"""

from __future__ import annotations

from fastapi import Depends, HTTPException, Request, status
from xcore.kernel.api import AuthPayload, get_current_user

from ..services.admin_service import SuperAdminService
from ..services.task_service import TaskService
from ..services.tenant_admin_service import TenantAdminService


# ── Extraction tenant_id ──────────────────────────────────────────────────────


def extract_tenant_id(request: Request) -> str | None:
    """
    Résout le tenant_id depuis `request.state.user`, déjà décodé et
    vérifié (signature RS256) par XAuthBackend. Le repli historique sur le
    header X-Tenant-Id brut et le JWT décodé sans vérification est
    supprimé : les six routeurs assemblés par `build_router` portent tous
    une dépendance `require_permission(...)` qui peuple `request.state.user`
    avant l'exécution du handler — ces replis n'étaient jamais atteints en
    pratique (audit xtasks Constat 7, même correctif que sur ~12 autres
    plugins de ce dépôt).
    """
    if hasattr(request.state, "user") and request.state.user:
        user = request.state.user
        return user.get("tenant_id") or user.get("user", {}).get("tenant_id")
    return None


def _require_tenant(request: Request) -> str:
    tid = extract_tenant_id(request)
    if not tid:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="tenant_id introuvable dans la requête",
        )
    return tid


# ── Factories de service (appelées dans les handlers, pas via Depends) ────────
#
# `ws`/`events` sont désormais reçus par closure depuis `Plugin.on_load()` →
# `build_router(db, ws, events)` → chaque `build_*_router(db, ws, events)`,
# au lieu d'être cherchés sur `request.app.state`/`request.state` : ce
# mécanisme n'était jamais alimenté (xtasks ne déclare aucun `app_state` via
# `add_middlewares`), donc `_get_events()` retournait toujours `None`, y
# compris sur le chemin HTTP — pas seulement IPC comme le documentait
# l'audit initial (Constat 6, root cause plus large que documentée).


def task_svc(db, request: Request, ws=None, events=None) -> TaskService:
    """Construit TaskService scopé au tenant, avec WS/xpulse si disponibles."""
    return TaskService(db, _require_tenant(request), ws=ws, events=events)


def tenant_admin_svc(db, request: Request, ws=None, events=None) -> TenantAdminService:
    """Construit TenantAdminService scopé au tenant de la requête."""
    return TenantAdminService(db, _require_tenant(request), ws=ws, events=events)


def super_admin_svc(db, ws=None, events=None) -> SuperAdminService:
    """Construit SuperAdminService sans contrainte de tenant."""
    return SuperAdminService(db, ws=ws, events=events)


# ── Dépendance actor_id (vrai Depends — pas besoin de db) ────────────────────


def actor_dep(
    current_user: AuthPayload = Depends(get_current_user),
) -> str:
    """Retourne le user_id (sub) du token JWT."""
    uid = current_user.get("sub") or ""
    if not uid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="user_id manquant dans le token",
        )
    return uid
