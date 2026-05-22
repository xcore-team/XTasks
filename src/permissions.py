"""
permissions.py — Helpers de permissions pour le plugin task_manager.

S'appuie sur les roles/permissions fournis par xcore-auth via AuthPayload.
Aucune logique JWT ici — tout est délégué à xcore-auth.
"""

from __future__ import annotations

from typing import Optional

from fastapi import HTTPException, status


class PermissionDenied(HTTPException):
    def __init__(self, detail: str = "Accès refusé"):
        super().__init__(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


def get_roles(user: dict) -> list[str]:
    """Extrait les rôles depuis le payload xcore-auth."""
    return list(user.get("roles", []))


def get_user_id(user: dict) -> str:
    sub = user.get("sub")
    if not sub:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token invalide")
    return str(sub)


def is_admin(user: dict) -> bool:
    return "admin" in get_roles(user)


def is_manager(user: dict) -> bool:
    roles = get_roles(user)
    return "manager" in roles or "admin" in roles


def is_employee(user: dict) -> bool:
    return bool(get_roles(user))  # tout utilisateur authentifié


def require_admin(user: dict) -> None:
    if not is_admin(user):
        raise PermissionDenied("Action réservée aux administrateurs")


def require_manager_or_admin(user: dict) -> None:
    if not is_manager(user):
        raise PermissionDenied("Action réservée aux managers et administrateurs")


def can_view_task(user: dict, task, user_id: str) -> bool:
    """
    Un utilisateur peut voir une tâche si :
    - il est admin
    - il est manager (accès son équipe)
    - il est le créateur
    - il est assigné à la tâche
    """
    if is_admin(user):
        return True
    if task.created_by == user_id:
        return True
    assignee_ids = {a.user_id for a in task.assignees}
    if user_id in assignee_ids:
        return True
    return False


def can_edit_task(user: dict, task, user_id: str) -> bool:
    """Admin et manager peuvent tout éditer ; employé seulement ses tâches."""
    if is_manager(user):
        return True
    return task.created_by == user_id


def can_update_progress(user: dict, task, user_id: str) -> bool:
    """Employé peut mettre à jour la progression de ses tâches assignées."""
    if is_manager(user):
        return True
    assignee_ids = {a.user_id for a in task.assignees}
    return user_id in assignee_ids


def assert_can_view(user: dict, task, user_id: str) -> None:
    if not can_view_task(user, task, user_id):
        raise PermissionDenied("Vous n'avez pas accès à cette tâche")


def assert_can_edit(user: dict, task, user_id: str) -> None:
    if not can_edit_task(user, task, user_id):
        raise PermissionDenied("Vous n'êtes pas autorisé à modifier cette tâche")


def assert_can_update_progress(user: dict, task, user_id: str) -> None:
    if not can_update_progress(user, task, user_id):
        raise PermissionDenied("Vous n'êtes pas assigné à cette tâche")