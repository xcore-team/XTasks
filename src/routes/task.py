"""
routes.py — Toutes les routes HTTP du plugin task_manager.

Montées automatiquement par XCore sous /plugins/task_manager/tasks/...
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from xcore.kernel.api.rbac import get_current_user

from xcore.kernel.api.rbac import AuthPayload


from ..permissions import (
    PermissionDenied,
    get_user_id,
    require_admin,
    require_manager_or_admin,
)
from ..schemas import (
    AssignPayload,
    CommentCreate,
    CommentOut,
    DashboardStats,
    PaginatedResponse,
    TaskCreate,
    TaskFilters,
    TaskOut,
    TaskPriority,
    TaskProgressUpdate,
    TaskStatus,
    TaskStatusUpdate,
    TaskUpdate,
    UnassignPayload,
)


def build_router(service) -> APIRouter:
    """
    Construit le router FastAPI avec accès au service injecté.
    Appelé depuis main.py une fois le service initialisé.
    """
    router = APIRouter(prefix="/tasks", tags=["task_manager"])

    # ── Liste & Création ──────────────────────────────────────────────────────

    @router.get("/", response_model=PaginatedResponse)
    async def list_tasks(
        page: int = Query(1, ge=1),
        page_size: int = Query(20, ge=1, le=100),
        status_filter: Optional[TaskStatus] = Query(None, alias="status"),
        priority: Optional[TaskPriority] = None,
        assigned_to: Optional[str] = None,
        team_id: Optional[str] = None,
        created_by: Optional[str] = None,
        overdue_only: bool = False,
        search: Optional[str] = None,
        user:dict  = Depends(get_current_user),
    ):
        """Liste les tâches avec filtres et pagination. Scoping automatique par rôle."""
        filters = TaskFilters(
            status=status_filter,
            priority=priority,
            assigned_to=assigned_to,
            team_id=team_id,
            created_by=created_by,
            overdue_only=overdue_only,
            search=search,
        )
        uid = get_user_id(user)
        return await service.list_tasks(filters, page, page_size, user, uid)

    @router.post("/", response_model=TaskOut, status_code=status.HTTP_201_CREATED)
    async def create_task(
        payload: TaskCreate,
        user: dict = Depends(get_current_user),
    ):
        """Crée une nouvelle tâche. Accessible à tous les utilisateurs authentifiés."""
        uid = get_user_id(user)
        return await service.create_task(payload, uid)

    # ── Stats & Overdue (avant {id} pour éviter collisions de routes) ─────────

    @router.get("/stats/dashboard", response_model=DashboardStats)
    async def dashboard(user: dict = Depends(get_current_user)):
        """Indicateurs opérationnels du tableau de bord."""
        uid = get_user_id(user)
        return await service.get_dashboard(user, uid)

    @router.get("/overdue", response_model=list[TaskOut])
    async def overdue_tasks(user: dict = Depends(get_current_user)):
        """Liste toutes les tâches en retard. Réservé aux managers et admins."""
        require_manager_or_admin(user)
        return await service.get_overdue()

    # ── Tâche unique ──────────────────────────────────────────────────────────

    @router.get("/{task_id}", response_model=TaskOut)
    async def get_task(task_id: str, user: dict = Depends(get_current_user)):
        """Récupère une tâche par son ID."""
        uid = get_user_id(user)
        try:
            return await service.get_task(task_id, user, uid)
        except Exception as e:
            if "introuvable" in str(e).lower():
                raise HTTPException(status_code=404, detail=str(e))
            raise

    @router.patch("/{task_id}", response_model=TaskOut)
    async def update_task(
        task_id: str,
        payload: TaskUpdate,
        user: dict = Depends(get_current_user),
    ):
        """Modifie les informations d'une tâche."""
        uid = get_user_id(user)
        return await service.update_task(task_id, payload, user, uid)

    @router.delete("/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
    async def delete_task(task_id: str, user: dict = Depends(get_current_user)):
        """Suppression logique d'une tâche."""
        uid = get_user_id(user)
        await service.delete_task(task_id, user, uid)

    @router.post("/{task_id}/archive", response_model=TaskOut)
    async def archive_task(task_id: str, user: dict = Depends(get_current_user)):
        """Archive une tâche (manager/admin)."""
        uid = get_user_id(user)
        return await service.archive_task(task_id, user, uid)

    @router.post("/{task_id}/duplicate", response_model=TaskOut, status_code=201)
    async def duplicate_task(task_id: str, user: dict = Depends(get_current_user)):
        """Duplique une tâche existante."""
        uid = get_user_id(user)
        return await service.duplicate_task(task_id, uid)

    # ── Workflow ──────────────────────────────────────────────────────────────

    @router.post("/{task_id}/status", response_model=TaskOut)
    async def change_status(
        task_id: str,
        payload: TaskStatusUpdate,
        user: dict = Depends(get_current_user),
    ):
        """Change le statut d'une tâche (transitions contrôlées)."""
        uid = get_user_id(user)
        try:
            return await service.change_status(task_id, payload, user, uid)
        except Exception as e:
            if "transition" in str(e).lower():
                raise HTTPException(status_code=422, detail=str(e))
            raise

    @router.post("/{task_id}/progress", response_model=TaskOut)
    async def update_progress(
        task_id: str,
        payload: TaskProgressUpdate,
        user: dict = Depends(get_current_user),
    ):
        """Met à jour le pourcentage d'avancement (0-100)."""
        uid = get_user_id(user)
        return await service.update_progress(task_id, payload.progress, user, uid)

    # ── Assignation ───────────────────────────────────────────────────────────

    @router.post("/{task_id}/assign")
    async def assign_users(
        task_id: str,
        payload: AssignPayload,
        user: dict = Depends(get_current_user),
    ):
        """Assigne un ou plusieurs utilisateurs à la tâche (manager/admin)."""
        uid = get_user_id(user)
        return await service.assign_users(task_id, payload, user, uid)

    @router.post("/{task_id}/unassign")
    async def unassign_user(
        task_id: str,
        payload: UnassignPayload,
        user: dict = Depends(get_current_user),
    ):
        """Retire un utilisateur de la tâche (manager/admin)."""
        uid = get_user_id(user)
        result = await service.unassign_user(task_id, payload.user_id, user, uid)
        if not result:
            raise HTTPException(status_code=404, detail="Assignation introuvable")
        return {"unassigned": payload.user_id}

    # ── Commentaires ──────────────────────────────────────────────────────────

    @router.post("/{task_id}/comments", response_model=CommentOut, status_code=201)
    async def add_comment(
        task_id: str,
        payload: CommentCreate,
        user: dict = Depends(get_current_user),
    ):
        """Ajoute un commentaire, une note manager ou un journal interne."""
        uid = get_user_id(user)
        return await service.add_comment(task_id, payload, user, uid)

    @router.get("/{task_id}/comments", response_model=list[CommentOut])
    async def get_comments(task_id: str, user: dict = Depends(get_current_user)):
        """Liste les commentaires d'une tâche."""
        uid = get_user_id(user)
        return await service.get_comments(task_id, user, uid)

    return router