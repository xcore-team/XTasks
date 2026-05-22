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
    Task,
    TaskAssignee,
    TaskStatus,
    TaskTag
)

from ..schemas import TaskFilters


class TaskNotFound(Exception):
    pass


class TransitionNotAllowed(Exception):
    pass


class TaskCruds:
    """Accès aux données pour les tâches."""

    # ── CRUD ──────────────────────────────────────────────────────────────────

    async def create(self, session: AsyncSession, data: dict) -> Task:
        task = Task(**{k: v for k, v in data.items() if k not in ("tags", "assignee_ids")})
        session.add(task)
        await session.flush()  # génère l'id

        for tag_name in data.get("tags", []):
            session.add(TaskTag(task_id=task.id, name=tag_name))

        for user_id in data.get("assignee_ids", []):
            session.add(TaskAssignee(
                task_id=task.id,
                user_id=user_id,
                assigned_by=data["created_by"],
            ))

        await session.flush()
        await session.refresh(task, ["assignees", "tags"])
        return task

    async def get_by_id(self, session: AsyncSession, task_id: str) -> Task:
        stmt = (
            select(Task)
            .options(
                selectinload(Task.assignees),
                selectinload(Task.tags),
            )
            .where(Task.id == task_id, Task.is_deleted.is_(False))
        )
        result = await session.execute(stmt)
        task = result.scalar_one_or_none()
        if task is None:
            raise TaskNotFound(f"Tâche '{task_id}' introuvable")
        return task

    async def update(self, session: AsyncSession, task_id: str, data: dict) -> Task:
        task = await self.get_by_id(session, task_id)
        for key, value in data.items():
            setattr(task, key, value)
        task.updated_at = datetime.now(timezone.utc)
        await session.flush()
        return task

    async def soft_delete(self, session: AsyncSession, task_id: str) -> Task:
        task = await self.get_by_id(session, task_id)
        task.is_deleted = True
        task.updated_at = datetime.now(timezone.utc)
        await session.flush()
        return task

    async def archive(self, session: AsyncSession, task_id: str) -> Task:
        task = await self.get_by_id(session, task_id)
        task.status = TaskStatus.ARCHIVED
        task.updated_at = datetime.now(timezone.utc)
        await session.flush()
        return task

    async def duplicate(self, session: AsyncSession, task_id: str, created_by: str) -> Task:
        original = await self.get_by_id(session, task_id)
        new_task = Task(
            title=f"[Copie] {original.title}",
            description=original.description,
            priority=original.priority,
            status=TaskStatus.TODO,
            due_date=original.due_date,
            team_id=original.team_id,
            created_by=created_by,
        )
        session.add(new_task)
        await session.flush()
        for tag in original.tags:
            session.add(TaskTag(task_id=new_task.id, name=tag.name))
        await session.flush()
        await session.refresh(new_task, ["assignees", "tags"])
        return new_task


    async def list_tasks(
        self,
        session: AsyncSession,
        filters: TaskFilters,
        page: int = 1,
        page_size: int = 20,
        user_id: Optional[str] = None,
        user_roles: Optional[list[str]] = None,
        team_ids: Optional[list[str]] = None,
    ) -> tuple[list[Task], int]:
        """
        Liste les tâches avec filtres + scoping par rôle :
          - admin    : toutes les tâches
          - manager  : tâches de son équipe (team_ids)
          - employé  : tâches assignées à lui
        """
        conditions = [Task.is_deleted.is_(False)]

        # Scoping par rôle
        roles = user_roles or []
        if "admin" not in roles:
            if "manager" in roles and team_ids:
                conditions.append(Task.team_id.in_(team_ids))
            elif user_id:
                conditions.append(
                    or_(
                        Task.created_by == user_id,
                        Task.id.in_(
                            select(TaskAssignee.task_id).where(
                                TaskAssignee.user_id == user_id
                            )
                        ),
                    )
                )

        # Filtres métier
        if filters.status:
            conditions.append(Task.status == filters.status)
        if filters.priority:
            conditions.append(Task.priority == filters.priority)
        if filters.team_id:
            conditions.append(Task.team_id == filters.team_id)
        if filters.created_by:
            conditions.append(Task.created_by == filters.created_by)
        if filters.assigned_to:
            conditions.append(
                Task.id.in_(
                    select(TaskAssignee.task_id).where(
                        TaskAssignee.user_id == filters.assigned_to
                    )
                )
            )
        if filters.overdue_only:
            now = datetime.now(timezone.utc)
            conditions.append(
                and_(
                    Task.due_date < now,
                    Task.status.notin_([TaskStatus.DONE, TaskStatus.CANCELLED, TaskStatus.ARCHIVED]),
                )
            )
        if filters.search:
            term = f"%{filters.search}%"
            conditions.append(
                or_(Task.title.ilike(term), Task.description.ilike(term))
            )

        where_clause = and_(*conditions)

        # Count
        count_stmt = select(func.count()).select_from(Task).where(where_clause)
        total = (await session.execute(count_stmt)).scalar_one()

        # Data
        stmt = (
            select(Task)
            .options(selectinload(Task.assignees), selectinload(Task.tags))
            .where(where_clause)
            .order_by(Task.due_date.asc().nullslast(), Task.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        rows = (await session.execute(stmt)).scalars().all()
        return list(rows), total

    async def get_overdue(self, session: AsyncSession) -> list[Task]:
        now = datetime.now(timezone.utc)
        stmt = (
            select(Task)
            .options(selectinload(Task.assignees), selectinload(Task.tags))
            .where(
                Task.is_deleted.is_(False),
                Task.due_date < now,
                Task.status.notin_([TaskStatus.DONE, TaskStatus.CANCELLED, TaskStatus.ARCHIVED]),
            )
            .order_by(Task.due_date.asc())
        )
        return list((await session.execute(stmt)).scalars().all())

