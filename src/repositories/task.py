"""Repository principal pour les tâches."""

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..models.enums import TaskStatus
from ..models.task import Task, TaskAssignee
from ..schemas.task import TaskFilter
from .base import BaseRepository


class TaskRepository(BaseRepository[Task]):
    def __init__(self) -> None:
        super().__init__(Task)

    # ── Lecture ──────────────────────────────────────────────────────────────

    async def get_by_id_for_tenant(
        self,
        session: AsyncSession,
        id: int,
        tenant_id: str,
        *,
        load_relations: bool = False,
    ) -> Optional[Task]:
        """Récupère une tâche par id + tenant. Charge les relations si demandé."""
        stmt = select(Task).where(Task.id == id).where(Task.tenant_id == tenant_id)
        if load_relations:
            stmt = stmt.options(
                selectinload(Task.assignees),
                selectinload(Task.comments),
                selectinload(Task.watchers),
                selectinload(Task.subtasks).selectinload(Task.assignees),
            )
        result = await session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_with_filters(
        self,
        session: AsyncSession,
        tenant_id: str,
        filters: TaskFilter,
    ) -> tuple[list[Task], int]:
        """
        Liste paginée avec filtres complets.
        Le filtre par assignee_id passe par un EXISTS sur task_assignees
        pour supporter le multi-assignement.
        """
        base = (
            select(Task)
            .where(Task.tenant_id == tenant_id)
            .options(selectinload(Task.assignees))
        )

        # ── Filtres texte ────────────────────────────────────────────────────
        if filters.search:
            pattern = f"%{filters.search}%"
            base = base.where(
                or_(
                    Task.title.ilike(pattern),
                    Task.description.ilike(pattern),
                )
            )

        # ── Filtres enum ────────────────────────────────────────────────────
        if filters.status:
            base = base.where(Task.status == filters.status)
        if filters.priority:
            base = base.where(Task.priority == filters.priority)
        if filters.type:
            base = base.where(Task.type == filters.type)
        if filters.category:
            base = base.where(Task.category == filters.category)

        # ── Filtres organisationnels ─────────────────────────────────────────
        if filters.project_id:
            base = base.where(Task.project_id == filters.project_id)
        if filters.branch_id:
            base = base.where(Task.branch_id == filters.branch_id)
        if filters.related_module:
            base = base.where(Task.related_module == filters.related_module)
        if filters.parent_task_id is not None:
            base = base.where(Task.parent_task_id == filters.parent_task_id)

        # ── Filtre assignor ─────────────────────────────────────────────────
        if filters.assignor_id:
            base = base.where(Task.assignor_id == filters.assignor_id)

        # ── Filtre assignee (multi-assignement → EXISTS) ──────────────────
        if filters.assignee_id:
            exists_sub = (
                select(TaskAssignee.id)
                .where(TaskAssignee.task_id == Task.id)
                .where(TaskAssignee.user_id == filters.assignee_id)
                .exists()
            )
            base = base.where(exists_sub)

        # ── Filtres temporels ────────────────────────────────────────────────
        if filters.due_before:
            base = base.where(Task.due_date <= filters.due_before)
        if filters.due_after:
            base = base.where(Task.due_date >= filters.due_after)
        if filters.created_after:
            base = base.where(Task.created_at >= filters.created_after)
        if filters.created_before:
            base = base.where(Task.created_at <= filters.created_before)

        # ── Tâches en retard ─────────────────────────────────────────────────
        if filters.overdue_only:
            now = datetime.now(timezone.utc)
            base = base.where(
                and_(
                    Task.due_date < now,
                    Task.status.notin_([TaskStatus.COMPLETED, TaskStatus.CANCELLED]),
                )
            )

        # ── Compte total (avant pagination) ─────────────────────────────────
        count_stmt = select(func.count()).select_from(base.subquery())
        total = (await session.execute(count_stmt)).scalar_one()

        # ── Tri ──────────────────────────────────────────────────────────────
        sort_col = getattr(Task, filters.sort_by, Task.created_at)
        order = sort_col.asc() if filters.sort_order == "asc" else sort_col.desc()
        base = base.order_by(order)

        # ── Pagination ───────────────────────────────────────────────────────
        offset = (filters.page - 1) * filters.per_page
        base = base.offset(offset).limit(filters.per_page)

        result = await session.execute(base)
        return list(result.scalars().all()), total

    async def get_subtasks(
        self,
        session: AsyncSession,
        parent_id: int,
        tenant_id: str,
    ) -> list[Task]:
        """Retourne toutes les sous-tâches d'une tâche."""
        result = await session.execute(
            select(Task)
            .where(Task.parent_task_id == parent_id)
            .where(Task.tenant_id == tenant_id)
            .options(selectinload(Task.assignees))
            .order_by(Task.created_at)
        )
        return list(result.scalars().all())

    async def get_overdue(
        self,
        session: AsyncSession,
        tenant_id: str,
    ) -> list[Task]:
        """Tâches actives dont la due_date est dépassée (pour sweep/notifs)."""
        now = datetime.now(timezone.utc)
        result = await session.execute(
            select(Task)
            .where(Task.tenant_id == tenant_id)
            .where(Task.due_date < now)
            .where(Task.status.notin_([TaskStatus.COMPLETED, TaskStatus.CANCELLED]))
            .options(selectinload(Task.assignees))
            .order_by(Task.due_date)
        )
        return list(result.scalars().all())

    # ── Assignés ─────────────────────────────────────────────────────────────

    async def get_assignees(
        self, session: AsyncSession, task_id: int
    ) -> list[TaskAssignee]:
        result = await session.execute(
            select(TaskAssignee)
            .where(TaskAssignee.task_id == task_id)
            .order_by(TaskAssignee.created_at)
        )
        return list(result.scalars().all())

    async def add_assignee(
        self,
        session: AsyncSession,
        task_id: int,
        user_id: str,
        tenant_id: str,
        role: Optional[str] = None,
    ) -> TaskAssignee:
        """Ajoute un assigné. Ignoré silencieusement si déjà présent."""
        existing = (
            await session.execute(
                select(TaskAssignee)
                .where(TaskAssignee.task_id == task_id)
                .where(TaskAssignee.user_id == user_id)
            )
        ).scalar_one_or_none()
        if existing:
            return existing
        assignee = TaskAssignee(
            task_id=task_id,
            user_id=user_id,
            tenant_id=tenant_id,
            role=role,
        )
        session.add(assignee)
        await session.flush()
        await session.refresh(assignee)
        return assignee

    async def remove_assignee(
        self,
        session: AsyncSession,
        task_id: int,
        user_id: str,
    ) -> bool:
        """Retire un assigné. Retourne True si supprimé, False si absent."""
        result = await session.execute(
            delete(TaskAssignee)
            .where(TaskAssignee.task_id == task_id)
            .where(TaskAssignee.user_id == user_id)
        )
        await session.flush()
        return result.rowcount > 0

    async def replace_assignees(
        self,
        session: AsyncSession,
        task_id: int,
        tenant_id: str,
        assignees: list[dict],
    ) -> list[TaskAssignee]:
        """
        Remplace la liste complète des assignés.
        assignees = [{"user_id": str, "role": str | None}, ...]
        """
        await session.execute(
            delete(TaskAssignee).where(TaskAssignee.task_id == task_id)
        )
        await session.flush()
        new_assignees = [
            TaskAssignee(
                task_id=task_id,
                user_id=a["user_id"],
                tenant_id=tenant_id,
                role=a.get("role"),
            )
            for a in assignees
        ]
        session.add_all(new_assignees)
        await session.flush()
        for a in new_assignees:
            await session.refresh(a)
        return new_assignees

    # ── Agrégats (dashboard) ─────────────────────────────────────────────────

    async def count_by_status(
        self, session: AsyncSession, tenant_id: str
    ) -> dict[str, int]:
        """Nombre de tâches par statut pour un tenant."""
        result = await session.execute(
            select(Task.status, func.count().label("n"))
            .where(Task.tenant_id == tenant_id)
            .group_by(Task.status)
        )
        return {row.status: row.n for row in result.all()}

    async def count_by_priority(
        self, session: AsyncSession, tenant_id: str
    ) -> dict[str, int]:
        """Nombre de tâches actives par priorité."""
        result = await session.execute(
            select(Task.priority, func.count().label("n"))
            .where(Task.tenant_id == tenant_id)
            .where(Task.status.notin_([TaskStatus.COMPLETED, TaskStatus.CANCELLED]))
            .group_by(Task.priority)
        )
        return {row.priority: row.n for row in result.all()}

    async def count_by_project(
        self, session: AsyncSession, tenant_id: str
    ) -> dict[str, int]:
        """Nombre de tâches actives par project_id."""
        result = await session.execute(
            select(Task.project_id, func.count().label("n"))
            .where(Task.tenant_id == tenant_id)
            .where(Task.project_id.isnot(None))
            .where(Task.status.notin_([TaskStatus.COMPLETED, TaskStatus.CANCELLED]))
            .group_by(Task.project_id)
        )
        return {row.project_id: row.n for row in result.all()}

    async def time_stats(self, session: AsyncSession, tenant_id: str) -> dict:
        """Statistiques temps (estimé, passé, progression moyenne)."""
        result = await session.execute(
            select(
                func.coalesce(func.sum(Task.estimated_hours), 0).label(
                    "total_estimated"
                ),
                func.coalesce(func.sum(Task.spent_hours), 0).label("total_spent"),
                func.coalesce(func.avg(Task.progress), 0).label("avg_progress"),
            ).where(Task.tenant_id == tenant_id)
        )
        row = result.one()
        return {
            "total_estimated_hours": float(row.total_estimated),
            "total_spent_hours": float(row.total_spent),
            "avg_progress": float(row.avg_progress),
        }

    async def completed_this_month(self, session: AsyncSession, tenant_id: str) -> int:
        """Tâches complétées dans les 30 derniers jours."""
        from datetime import timedelta

        since = datetime.now(timezone.utc) - timedelta(days=30)
        result = await session.execute(
            select(func.count())
            .select_from(Task)
            .where(Task.tenant_id == tenant_id)
            .where(Task.status == TaskStatus.COMPLETED)
            .where(Task.completed_date >= since)
        )
        return result.scalar_one()

    async def cancelled_this_month(self, session: AsyncSession, tenant_id: str) -> int:
        """Tâches annulées dans les 30 derniers jours (basé sur updated_at,
        `Task` n'a pas de colonne dédiée à la date d'annulation)."""
        from datetime import timedelta

        since = datetime.now(timezone.utc) - timedelta(days=30)
        result = await session.execute(
            select(func.count())
            .select_from(Task)
            .where(Task.tenant_id == tenant_id)
            .where(Task.status == TaskStatus.CANCELLED)
            .where(Task.updated_at >= since)
        )
        return result.scalar_one()

    async def on_time_completion_rate(
        self, session: AsyncSession, tenant_id: str
    ) -> float:
        """
        Taux de complétion dans les délais sur les 30 derniers jours.
        = tâches complétées avant due_date / total complétées avec due_date.
        """
        from datetime import timedelta

        since = datetime.now(timezone.utc) - timedelta(days=30)
        total_result = await session.execute(
            select(func.count())
            .select_from(Task)
            .where(Task.tenant_id == tenant_id)
            .where(Task.status == TaskStatus.COMPLETED)
            .where(Task.completed_date >= since)
            .where(Task.due_date.isnot(None))
        )
        total = total_result.scalar_one()
        if total == 0:
            return 1.0

        on_time_result = await session.execute(
            select(func.count())
            .select_from(Task)
            .where(Task.tenant_id == tenant_id)
            .where(Task.status == TaskStatus.COMPLETED)
            .where(Task.completed_date >= since)
            .where(Task.due_date.isnot(None))
            .where(Task.completed_date <= Task.due_date)
        )
        on_time = on_time_result.scalar_one()
        return round(on_time / total, 4)

    async def workload_by_assignee(
        self,
        session: AsyncSession,
        tenant_id: str,
        *,
        limit: int = 10,
    ) -> list[dict]:
        """
        Charge de travail par assigné (tâches actives).
        Retourne les `limit` utilisateurs les plus chargés.
        """
        now = datetime.now(timezone.utc)
        from datetime import timedelta

        since = now - timedelta(days=30)

        # Tâches actives par user
        active_sub = (
            select(
                TaskAssignee.user_id,
                func.count().label("active_tasks"),
            )
            .join(Task, Task.id == TaskAssignee.task_id)
            .where(TaskAssignee.tenant_id == tenant_id)
            .where(Task.status.notin_([TaskStatus.COMPLETED, TaskStatus.CANCELLED]))
            .group_by(TaskAssignee.user_id)
            .order_by(func.count().desc())
            .limit(limit)
            .subquery()
        )

        result = await session.execute(select(active_sub))
        rows = result.all()

        workload = []
        for row in rows:
            # Tâches en retard
            overdue = await session.execute(
                select(func.count())
                .select_from(TaskAssignee)
                .join(Task, Task.id == TaskAssignee.task_id)
                .where(TaskAssignee.user_id == row.user_id)
                .where(TaskAssignee.tenant_id == tenant_id)
                .where(Task.due_date < now)
                .where(Task.status.notin_([TaskStatus.COMPLETED, TaskStatus.CANCELLED]))
            )
            # Complétées ce mois
            completed = await session.execute(
                select(func.count())
                .select_from(TaskAssignee)
                .join(Task, Task.id == TaskAssignee.task_id)
                .where(TaskAssignee.user_id == row.user_id)
                .where(TaskAssignee.tenant_id == tenant_id)
                .where(Task.status == TaskStatus.COMPLETED)
                .where(Task.completed_date >= since)
            )
            workload.append(
                {
                    "user_id": row.user_id,
                    "active_tasks": row.active_tasks,
                    "overdue_tasks": overdue.scalar_one(),
                    "completed_this_month": completed.scalar_one(),
                }
            )
        return workload

    # ── Méthodes pour le service cron ────────────────────────────────────────

    async def get_all_overdue(self, session: AsyncSession) -> list[Task]:
        """Toutes les tâches en retard, tous tenants confondus."""
        now = datetime.now(timezone.utc)
        result = await session.execute(
            select(Task)
            .where(Task.due_date < now)
            .where(Task.status.notin_([TaskStatus.COMPLETED, TaskStatus.CANCELLED]))
            .options(selectinload(Task.assignees))
            .order_by(Task.due_date)
        )
        return list(result.scalars().all())

    async def get_due_between(
        self,
        session: AsyncSession,
        after: datetime,
        before: datetime,
    ) -> list[Task]:
        """Tâches actives dont la due_date tombe dans [after, before]."""
        result = await session.execute(
            select(Task)
            .where(Task.due_date >= after)
            .where(Task.due_date <= before)
            .where(Task.status.notin_([TaskStatus.COMPLETED, TaskStatus.CANCELLED]))
            .options(selectinload(Task.assignees))
            .order_by(Task.due_date)
        )
        return list(result.scalars().all())

    async def get_stale(
        self,
        session: AsyncSession,
        inactive_since: datetime,
    ) -> list[Task]:
        """
        Tâches IN_PROGRESS ou BLOCKED sans aucune activité depuis
        `inactive_since`. Utilise updated_at comme proxy d'activité.
        """
        result = await session.execute(
            select(Task)
            .where(Task.status.in_([TaskStatus.IN_PROGRESS, TaskStatus.BLOCKED]))
            .where(Task.updated_at < inactive_since)
            .options(selectinload(Task.assignees))
            .order_by(Task.updated_at)
        )
        return list(result.scalars().all())

    async def get_active_tenants(self, session: AsyncSession) -> list[str]:
        """Liste des tenant_id ayant au moins une tâche active."""
        result = await session.execute(
            select(Task.tenant_id)
            .where(Task.status.notin_([TaskStatus.COMPLETED, TaskStatus.CANCELLED]))
            .distinct()
        )
        return [row[0] for row in result.all()]

    async def count_overdue(self, session: AsyncSession, tenant_id: str) -> int:
        """Nombre de tâches en retard pour un tenant."""
        now = datetime.now(timezone.utc)
        result = await session.execute(
            select(func.count())
            .select_from(Task)
            .where(Task.tenant_id == tenant_id)
            .where(Task.due_date < now)
            .where(Task.status.notin_([TaskStatus.COMPLETED, TaskStatus.CANCELLED]))
        )
        return result.scalar_one()

    async def count_by_status_for_tenant(
        self,
        session: AsyncSession,
        tenant_id: str,
        status: str,
    ) -> int:
        result = await session.execute(
            select(func.count())
            .select_from(Task)
            .where(Task.tenant_id == tenant_id)
            .where(Task.status == status)
        )
        return result.scalar_one()

    async def count_completed_since(
        self,
        session: AsyncSession,
        tenant_id: str,
        since: datetime,
    ) -> int:
        """Tâches complétées depuis `since` pour un tenant."""
        result = await session.execute(
            select(func.count())
            .select_from(Task)
            .where(Task.tenant_id == tenant_id)
            .where(Task.status == TaskStatus.COMPLETED)
            .where(Task.completed_date >= since)
        )
        return result.scalar_one()
