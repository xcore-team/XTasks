"""
repository.py — Repository Pattern pour le plugin task_manager.

Toutes les requêtes SQL passent ici. Les services ne touchent jamais
directement SQLAlchemy.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..models import (
    ALLOWED_TRANSITIONS,
    Task,
    TaskAssignee,
    TaskComment,
    TaskHistory,
    TaskStatus,
)

from .task_crud import TaskCruds


class TaskNotFound(Exception):
    pass


class TransitionNotAllowed(Exception):
    pass


class TaskRepository(TaskCruds):
    """Accès aux données pour les tâches."""
    # ── Status ────────────────────────────────────────────────────────────────

    async def change_status(
        self,
        session: AsyncSession,
        task_id: str,
        new_status: TaskStatus,
        user_id: str,
    ) -> Task:
        task = await self.get_by_id(session, task_id)
        current = TaskStatus(task.status)

        allowed = ALLOWED_TRANSITIONS.get(current, [])
        if new_status not in allowed:
            raise TransitionNotAllowed(
                f"Transition '{current.value}' → '{new_status.value}' non autorisée. "
                f"Autorisées : {[s.value for s in allowed]}"
            )

        old_status = task.status
        task.status = new_status
        task.updated_at = datetime.now(timezone.utc)

        if new_status == TaskStatus.DONE:
            task.completed_at = datetime.now(timezone.utc)
            task.progress = 100

        session.add(TaskHistory(
            task_id=task.id,
            user_id=user_id,
            event="status_changed",
            description=f"Statut modifié : {old_status} → {new_status.value}",
            old_value=old_status,
            new_value=new_status.value,
        ))
        await session.flush()
        return task

    # ── Assignations ──────────────────────────────────────────────────────────

    async def assign_users(
        self,
        session: AsyncSession,
        task_id: str,
        user_ids: list[str],
        assigned_by: str,
    ) -> list[str]:
        """Assigne des utilisateurs, ignore les doublons. Retourne les nouveaux."""
        task = await self.get_by_id(session, task_id)
        existing = {a.user_id for a in task.assignees}
        added = []
        for uid in user_ids:
            if uid not in existing:
                session.add(TaskAssignee(task_id=task_id, user_id=uid, assigned_by=assigned_by))
                session.add(TaskHistory(
                    task_id=task_id,
                    user_id=assigned_by,
                    event="user_assigned",
                    description=f"Utilisateur {uid} assigné",
                    new_value=uid,
                ))
                added.append(uid)
        await session.flush()
        return added

    async def unassign_user(
        self, session: AsyncSession, task_id: str, user_id: str, by: str
    ) -> bool:
        stmt = select(TaskAssignee).where(
            TaskAssignee.task_id == task_id,
            TaskAssignee.user_id == user_id,
        )
        assignee = (await session.execute(stmt)).scalar_one_or_none()
        if not assignee:
            return False
        await session.delete(assignee)
        session.add(TaskHistory(
            task_id=task_id,
            user_id=by,
            event="user_unassigned",
            description=f"Utilisateur {user_id} retiré",
            old_value=user_id,
        ))
        await session.flush()
        return True

    # ── Commentaires ──────────────────────────────────────────────────────────

    async def add_comment(
        self,
        session: AsyncSession,
        task_id: str,
        user_id: str,
        content: str,
        comment_type: str,
    ) -> TaskComment:
        await self.get_by_id(session, task_id)  # vérifie existence
        comment = TaskComment(
            task_id=task_id,
            user_id=user_id,
            content=content,
            comment_type=comment_type,
        )
        session.add(comment)
        session.add(TaskHistory(
            task_id=task_id,
            user_id=user_id,
            event="comment_added",
            description="Commentaire ajouté",
        ))
        await session.flush()
        return comment

    async def get_comments(
        self, session: AsyncSession, task_id: str
    ) -> list[TaskComment]:
        await self.get_by_id(session, task_id)
        stmt = (
            select(TaskComment)
            .where(TaskComment.task_id == task_id, TaskComment.is_deleted.is_(False))
            .order_by(TaskComment.created_at.asc())
        )
        return list((await session.execute(stmt)).scalars().all())

    # ── Historique ────────────────────────────────────────────────────────────

    async def get_history(
        self, session: AsyncSession, task_id: str
    ) -> list[TaskHistory]:
        stmt = (
            select(TaskHistory)
            .where(TaskHistory.task_id == task_id)
            .order_by(TaskHistory.created_at.asc())
        )
        return list((await session.execute(stmt)).scalars().all())

    # ── Statistiques ─────────────────────────────────────────────────────────

    async def get_stats(
        self,
        session: AsyncSession,
        team_id: Optional[str] = None,
    ) -> dict:
        base_cond = [Task.is_deleted.is_(False)]
        if team_id:
            base_cond.append(Task.team_id == team_id)

        now = datetime.now(timezone.utc)

        async def count_where(*extra) -> int:
            stmt = select(func.count()).select_from(Task).where(and_(*base_cond, *extra))
            return (await session.execute(stmt)).scalar_one()

        open_tasks = await count_where(
            Task.status.notin_([TaskStatus.DONE, TaskStatus.CANCELLED, TaskStatus.ARCHIVED])
        )
        done_tasks = await count_where(Task.status == TaskStatus.DONE)
        overdue = await count_where(
            Task.due_date < now,
            Task.status.notin_([TaskStatus.DONE, TaskStatus.CANCELLED, TaskStatus.ARCHIVED]),
        )
        in_progress = await count_where(Task.status == TaskStatus.PROGRESS)
        blocked = await count_where(Task.status == TaskStatus.BLOCKED)

        # Temps moyen de clôture (en heures)
        avg_stmt = (
            select(func.avg(
                func.julianday(Task.completed_at) - func.julianday(Task.created_at)
            ) * 24)
            .where(and_(*base_cond, Task.completed_at.isnot(None)))
        )
        avg_hours = (await session.execute(avg_stmt)).scalar_one()

        # Charge par utilisateur
        load_stmt = (
            select(TaskAssignee.user_id, func.count(Task.id))
            .join(Task, Task.id == TaskAssignee.task_id)
            .where(
                and_(*base_cond),
                Task.status.notin_([TaskStatus.DONE, TaskStatus.CANCELLED, TaskStatus.ARCHIVED]),
            )
            .group_by(TaskAssignee.user_id)
        )
        load_rows = (await session.execute(load_stmt)).all()
        load_by_user = {row[0]: row[1] for row in load_rows}

        # Par priorité
        prio_stmt = (
            select(Task.priority, func.count())
            .where(and_(*base_cond))
            .group_by(Task.priority)
        )
        prio_rows = (await session.execute(prio_stmt)).all()

        # Par statut
        status_stmt = (
            select(Task.status, func.count())
            .where(and_(*base_cond))
            .group_by(Task.status)
        )
        status_rows = (await session.execute(status_stmt)).all()

        return {
            "open_tasks": open_tasks,
            "done_tasks": done_tasks,
            "overdue_tasks": overdue,
            "in_progress_tasks": in_progress,
            "blocked_tasks": blocked,
            "avg_completion_time_hours": round(avg_hours, 2) if avg_hours else None,
            "load_by_user": load_by_user,
            "tasks_by_priority": {r[0]: r[1] for r in prio_rows},
            "tasks_by_status": {r[0]: r[1] for r in status_rows},
        }