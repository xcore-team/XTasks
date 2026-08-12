"""Repository pour les commentaires de tâches."""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.task import TaskComment
from .base import BaseRepository


class TaskCommentRepository(BaseRepository[TaskComment]):
    def __init__(self) -> None:
        super().__init__(TaskComment)

    async def list_for_task(
        self,
        session: AsyncSession,
        task_id: int,
        tenant_id: str,
        *,
        include_deleted: bool = False,
        page: int = 1,
        per_page: int = 50,
    ) -> tuple[list[TaskComment], int]:
        """Commentaires d'une tâche, paginés, soft-deletes exclus par défaut."""
        base = (
            select(TaskComment)
            .where(TaskComment.task_id == task_id)
            .where(TaskComment.tenant_id == tenant_id)
        )
        if not include_deleted:
            base = base.where(TaskComment.is_deleted.is_(False))

        total = (
            await session.execute(select(func.count()).select_from(base.subquery()))
        ).scalar_one()

        base = (
            base.order_by(TaskComment.created_at)
            .offset((page - 1) * per_page)
            .limit(per_page)
        )
        result = await session.execute(base)
        return list(result.scalars().all()), total

    async def get_for_task_and_tenant(
        self,
        session: AsyncSession,
        comment_id: int,
        task_id: int,
        tenant_id: str,
    ) -> TaskComment | None:
        """Récupère un commentaire en vérifiant task_id et tenant_id."""
        result = await session.execute(
            select(TaskComment)
            .where(TaskComment.id == comment_id)
            .where(TaskComment.task_id == task_id)
            .where(TaskComment.tenant_id == tenant_id)
        )
        return result.scalar_one_or_none()

    async def soft_delete(
        self,
        session: AsyncSession,
        comment: TaskComment,
    ) -> TaskComment:
        """Marque le commentaire comme supprimé sans effacer la ligne."""
        from datetime import datetime, timezone

        comment.is_deleted = True
        comment.edited_at = datetime.now(timezone.utc)
        session.add(comment)
        await session.flush()
        await session.refresh(comment)
        return comment
