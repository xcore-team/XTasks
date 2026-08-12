"""Repository pour le journal d'audit des tâches."""

from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.enums import ActivityAction
from ..models.task import TaskActivity
from .base import BaseRepository


class TaskActivityRepository(BaseRepository[TaskActivity]):
    def __init__(self) -> None:
        super().__init__(TaskActivity)

    async def log(
        self,
        session: AsyncSession,
        *,
        task_id: int,
        tenant_id: str,
        actor_id: str,
        action: ActivityAction,
        field: Optional[str] = None,
        old_value: Optional[dict] = None,
        new_value: Optional[dict] = None,
        note: Optional[str] = None,
    ) -> TaskActivity:
        """Crée une entrée d'audit. Appelé par le service, jamais par le routeur."""
        entry = TaskActivity(
            task_id=task_id,
            tenant_id=tenant_id,
            actor_id=actor_id,
            action=action,
            field=field,
            old_value=old_value,
            new_value=new_value,
            note=note,
        )
        session.add(entry)
        await session.flush()
        await session.refresh(entry)
        return entry

    async def list_for_task(
        self,
        session: AsyncSession,
        task_id: int,
        tenant_id: str,
        *,
        actor_id: Optional[str] = None,
        action: Optional[ActivityAction] = None,
        field: Optional[str] = None,
        after=None,
        before=None,
        page: int = 1,
        per_page: int = 50,
    ) -> tuple[list[TaskActivity], int]:
        """Journal d'activité paginé d'une tâche avec filtres optionnels."""
        base = (
            select(TaskActivity)
            .where(TaskActivity.task_id == task_id)
            .where(TaskActivity.tenant_id == tenant_id)
        )
        if actor_id:
            base = base.where(TaskActivity.actor_id == actor_id)
        if action:
            base = base.where(TaskActivity.action == action)
        if field:
            base = base.where(TaskActivity.field == field)
        if after:
            base = base.where(TaskActivity.created_at >= after)
        if before:
            base = base.where(TaskActivity.created_at <= before)

        total = (
            await session.execute(select(func.count()).select_from(base.subquery()))
        ).scalar_one()

        base = (
            base.order_by(TaskActivity.created_at.desc())
            .offset((page - 1) * per_page)
            .limit(per_page)
        )
        result = await session.execute(base)
        return list(result.scalars().all()), total

    async def list_for_actor(
        self,
        session: AsyncSession,
        actor_id: str,
        tenant_id: str,
        *,
        page: int = 1,
        per_page: int = 50,
    ) -> tuple[list[TaskActivity], int]:
        """Toutes les actions d'un utilisateur sur le tenant (audit user)."""
        base = (
            select(TaskActivity)
            .where(TaskActivity.actor_id == actor_id)
            .where(TaskActivity.tenant_id == tenant_id)
        )
        total = (
            await session.execute(select(func.count()).select_from(base.subquery()))
        ).scalar_one()

        base = (
            base.order_by(TaskActivity.created_at.desc())
            .offset((page - 1) * per_page)
            .limit(per_page)
        )
        result = await session.execute(base)
        return list(result.scalars().all()), total
