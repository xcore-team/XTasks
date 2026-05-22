"""
services.py — Couche service pour task_manager.

Orchestre repository + events + cache.
Les routes HTTP appellent uniquement cette couche.
"""

from __future__ import annotations

import logging

from .events import TaskEventPublisher
from ..models import TaskStatus
from ..repositories import TaskRepository
from ..schemas import (
    AssignPayload,
    CommentCreate,
    DashboardStats,
    PaginatedResponse,
    TaskCreate,
    TaskFilters,
    TaskOut,
    TaskStatusUpdate,
    TaskUpdate,
    CommentOut,
)

logger = logging.getLogger("xcore.plugin.task_manager.services")

CACHE_TTL = 120  # secondes


class TaskService:
    """
    Service principal du plugin task_manager.

    Reçoit db (AsyncSQLAdapter), cache (CacheService), events (TaskEventPublisher).
    """

    def __init__(self, db, cache, publisher: TaskEventPublisher) -> None:
        self._db = db
        self._cache = cache
        self._publisher = publisher
        self._repo = TaskRepository()

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _cache_key(self, task_id: str) -> str:
        return f"task_manager:task:{task_id}"

    async def _invalidate(self, task_id: str) -> None:
        await self._cache.delete(self._cache_key(task_id))

    # ── CRUD ──────────────────────────────────────────────────────────────────

    async def create_task(self, payload: TaskCreate, created_by: str) -> TaskOut:
        data = payload.model_dump()
        data["created_by"] = created_by
        async with self._db.session() as session:
            task = await self._repo.create(session, data)
            out = TaskOut.from_orm_with_tags(task)
        await self._publisher.task_created(task, created_by)
        return out

    async def get_task(self, task_id: str, user: dict, user_id: str) -> TaskOut:
        from ..permissions import assert_can_view
        cached = await self._cache.get(self._cache_key(task_id))
        if cached:
            return TaskOut(**cached)
        async with self._db.session() as session:
            task = await self._repo.get_by_id(session, task_id)
            assert_can_view(user, task, user_id)
            out = TaskOut.from_orm_with_tags(task)
        await self._cache.set(self._cache_key(task_id), out.model_dump(), ttl=CACHE_TTL)
        return out

    async def update_task(
        self, task_id: str, payload: TaskUpdate, user: dict, user_id: str
    ) -> TaskOut:
        from ..permissions import assert_can_edit
        changes = payload.model_dump(exclude_none=True)
        async with self._db.session() as session:
            task = await self._repo.get_by_id(session, task_id)
            assert_can_edit(user, task, user_id)
            task = await self._repo.update(session, task_id, changes)
            out = TaskOut.from_orm_with_tags(task)
        await self._invalidate(task_id)
        await self._publisher.task_updated(task, user_id, changes)
        return out

    async def delete_task(self, task_id: str, user: dict, user_id: str) -> None:
        from ..permissions import assert_can_edit
        async with self._db.session() as session:
            task = await self._repo.get_by_id(session, task_id)
            assert_can_edit(user, task, user_id)
            await self._repo.soft_delete(session, task_id)
        await self._invalidate(task_id)
        users = [u.user_id for u in task.assignees]
        await self._publisher.task_deleted(task_id, user_id, users)

    async def archive_task(self, task_id: str, user: dict, user_id: str) -> TaskOut:
        from ..permissions import require_manager_or_admin
        require_manager_or_admin(user)
        async with self._db.session() as session:
            task = await self._repo.archive(session, task_id)
            out = TaskOut.from_orm_with_tags(task)
        await self._invalidate(task_id)
        return out

    async def duplicate_task(self, task_id: str, user_id: str) -> TaskOut:
        async with self._db.session() as session:
            task = await self._repo.duplicate(session, task_id, user_id)
            out = TaskOut.from_orm_with_tags(task)
        await self._publisher.task_created(task, user_id)
        return out

    # ── Liste ─────────────────────────────────────────────────────────────────

    async def list_tasks(
        self,
        filters: TaskFilters,
        page: int,
        page_size: int,
        user: dict,
        user_id: str,
    ) -> PaginatedResponse:
        from ..permissions import get_roles
        roles = get_roles(user)
        async with self._db.session() as session:
            tasks, total = await self._repo.list_tasks(
                session,
                filters,
                page=page,
                page_size=page_size,
                user_id=user_id,
                user_roles=roles,
            )
        items = [TaskOut.from_orm_with_tags(t) for t in tasks]
        pages = (total + page_size - 1) // page_size
        return PaginatedResponse(items=items, total=total, page=page, page_size=page_size, pages=pages)

    # ── Statut ────────────────────────────────────────────────────────────────

    async def change_status(
        self, task_id: str, payload: TaskStatusUpdate, user: dict, user_id: str
    ) -> TaskOut:
        from ..permissions import assert_can_edit
        async with self._db.session() as session:
            task = await self._repo.get_by_id(session, task_id)
            assert_can_edit(user, task, user_id)
            old_status = task.status
            task = await self._repo.change_status(session, task_id, payload.status, user_id)
            if payload.comment:
                await self._repo.add_comment(session, task_id, user_id, payload.comment, "comment")
            out = TaskOut.from_orm_with_tags(task)

        await self._invalidate(task_id)
        await self._publisher.task_status_changed(
            task, 
            old_status, 
            payload.status.value, 
            user_id, [u.user_id for u in  task.assignees]
            )
        if payload.status == TaskStatus.DONE:
            await self._publisher.task_completed(task, user_id)
        return out

    async def update_progress(
        self, task_id: str, progress: int, user: dict, user_id: str
    ) -> TaskOut:
        from ..permissions import assert_can_update_progress
        async with self._db.session() as session:
            task = await self._repo.get_by_id(session, task_id)
            assert_can_update_progress(user, task, user_id)
            task = await self._repo.update(session, task_id, {"progress": progress})
            out = TaskOut.from_orm_with_tags(task)
        await self._invalidate(task_id)
        return out

    # ── Assignations ──────────────────────────────────────────────────────────

    async def assign_users(
        self, task_id: str, payload: AssignPayload, user: dict, user_id: str
    ) -> dict:
        from ..permissions import require_manager_or_admin
        require_manager_or_admin(user)
        async with self._db.session() as session:
            added = await self._repo.assign_users(session, task_id, payload.user_ids, user_id)
        await self._invalidate(task_id)
        if added:
            await self._publisher.task_assigned(task_id, added, user_id)
        return {"assigned": added, "skipped": [u for u in payload.user_ids if u not in added]}

    async def unassign_user(
        self, task_id: str, user_id_target: str, user: dict, user_id: str
    ) -> bool:
        from ..permissions import require_manager_or_admin
        require_manager_or_admin(user)
        async with self._db.session() as session:
            result = await self._repo.unassign_user(session, task_id, user_id_target, user_id)
        await self._invalidate(task_id)
        return result

    # ── Commentaires ──────────────────────────────────────────────────────────

    async def add_comment(
        self, task_id: str, payload: CommentCreate, user: dict, user_id: str
    ) -> CommentOut:
        # Manager requis pour les notes internes
        if payload.comment_type.value in ("note", "internal"):
            from ..permissions import require_manager_or_admin
            require_manager_or_admin(user)
            
        async with self._db.session() as session:
            tasks = await self._repo.get_by_id(session=session, task_id=task_id)
            comment = await self._repo.add_comment(
                session, task_id, user_id, payload.content, payload.comment_type.value
            )
            out = CommentOut.model_validate(comment)
        await self._publisher.task_commented(task_id, comment.id, user_id, [u.assignees for u in tasks])
        return out

    async def get_comments(self, task_id: str, user: dict, user_id: str) -> list[CommentOut]:
        async with self._db.session() as session:
            task = await self._repo.get_by_id(session, task_id)
            from ..permissions import assert_can_view
            assert_can_view(user, task, user_id)
            comments = await self._repo.get_comments(session, task_id)
        return [CommentOut.model_validate(c) for c in comments]

    # ── Dashboard / Stats ─────────────────────────────────────────────────────

    async def get_dashboard(self, user: dict, user_id: str) -> DashboardStats:
        cache_key = f"task_manager:dashboard:{user_id}"
        cached = await self._cache.get(cache_key)
        if cached:
            return DashboardStats(**cached)

        from ..permissions import get_roles
        roles = get_roles(user)
        team_id = None  # manager peut filtrer sur son équipe si besoin

        async with self._db.session() as session:
            stats = await self._repo.get_stats(session, team_id=team_id)

        result = DashboardStats(**stats)
        await self._cache.set(cache_key, result.model_dump(), ttl=60)
        return result

    async def get_overdue(self) -> list[TaskOut]:
        async with self._db.session() as session:
            tasks = await self._repo.get_overdue(session)
        return [TaskOut.from_orm_with_tags(t) for t in tasks]

    async def check_and_notify_overdue(self) -> None:
        """Appelé par le scheduler pour détecter et notifier les tâches en retard."""
        tasks_out = await self.get_overdue()
        if tasks_out:
            logger.info(f"[task_manager] {len(tasks_out)} tâche(s) en retard détectée(s)")
            async with self._db.session() as session:
                tasks = await self._repo.get_overdue(session)
            await self._publisher.task_overdue(tasks)