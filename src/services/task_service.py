"""
Service métier du plugin tasks.

Responsabilités :
  - Validation du workflow de statut
  - Orchestration création / mise à jour / suppression
  - Gestion des assignés et des watchers
  - Journalisation via TaskActivityRepository
  - Diffusion des événements WebSocket
  - Assemblage des KPIs du dashboard

Le service ne connaît pas FastAPI : il reçoit des schémas Pydantic
et retourne des schémas Pydantic. Les sessions DB sont ouvertes ici.
"""

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import select

from ..models.enums import ALLOWED_TRANSITIONS, ActivityAction, TaskStatus
from ..models.task import Task, TaskComment, TaskWatcher
from ..repositories.activity import TaskActivityRepository
from ..repositories.comment import TaskCommentRepository
from ..repositories.task import TaskRepository
from ..schemas.activity import ActivityFilter, ActivityListResponse, ActivityResponse
from ..schemas.comment import (
    CommentCreate,
    CommentListResponse,
    CommentResponse,
    CommentUpdate,
)
from ..schemas.dashboard import (
    TaskDashboard,
    TaskPriorityBreakdown,
    TaskStatusBreakdown,
    UserWorkload,
)
from ..schemas.task import (
    TaskAssigneeOut,
    TaskCreate,
    TaskFilter,
    TaskListResponse,
    TaskProgressUpdate,
    TaskResponse,
    TaskStatusUpdate,
    TaskStep,
    TaskSummary,
    TaskUpdate,
)
from .exceptions import (
    CommentNotFoundError,
    ForbiddenError,
    InvalidStatusTransitionError,
    TaskNotFoundError,
)
from .notifications import PulseNotifier


class TaskService:
    def __init__(self, db, tenant_id: str, ws=None, events=None) -> None:
        self._db = db
        self.tenant_id = tenant_id
        self._ws = ws
        self._pulse = PulseNotifier(events)
        self._tasks = TaskRepository()
        self._comments = TaskCommentRepository()
        self._activities = TaskActivityRepository()

    # ── WebSocket ─────────────────────────────────────────────────────────────

    async def _broadcast(self, event: str, data: dict) -> None:
        if not self._ws:
            return
        try:
            await self._ws.broadcast(
                channel="tasks",
                event=event,
                data={"tenant_id": self.tenant_id, **data},
            )
        except Exception:
            pass

    # ── Helpers ORM → schéma ─────────────────────────────────────────────────

    @staticmethod
    def _assignees_out(task: Task) -> list[TaskAssigneeOut]:
        return [
            TaskAssigneeOut(
                user_id=a.user_id,
                role=a.role,
                created_at=a.created_at,
            )
            for a in task.assignees
        ]

    @staticmethod
    def _steps_out(task: Task) -> list[TaskStep] | None:
        if not task.steps:
            return None
        return [TaskStep(**s) for s in task.steps]

    def _to_response(self, task: Task) -> TaskResponse:
        return TaskResponse(
            id=task.id,
            tenant_id=task.tenant_id,
            title=task.title,
            description=task.description,
            type=task.type,
            category=task.category,
            tags=task.tags,
            project_id=task.project_id,
            branch_id=task.branch_id,
            related_module=task.related_module,
            parent_task_id=task.parent_task_id,
            assignees=self._assignees_out(task),
            assignor_id=task.assignor_id,
            status=task.status,
            priority=task.priority,
            start_date=task.start_date,
            due_date=task.due_date,
            completed_date=task.completed_date,
            estimated_hours=task.estimated_hours,
            spent_hours=task.spent_hours,
            progress=task.progress,
            steps=self._steps_out(task),
            extra_metadata=task.extra_metadata,
            is_overdue=task.is_overdue(),
            created_at=task.created_at,
            updated_at=task.updated_at,
        )

    def _to_summary(self, task: Task) -> TaskSummary:
        return TaskSummary(
            id=task.id,
            tenant_id=task.tenant_id,
            title=task.title,
            type=task.type,
            category=task.category,
            tags=task.tags,
            project_id=task.project_id,
            branch_id=task.branch_id,
            assignees=self._assignees_out(task),
            assignor_id=task.assignor_id,
            status=task.status,
            priority=task.priority,
            due_date=task.due_date,
            progress=task.progress,
            is_overdue=task.is_overdue(),
            created_at=task.created_at,
            updated_at=task.updated_at,
        )

    # ── Workflow ──────────────────────────────────────────────────────────────

    def _validate_transition(self, from_status: str, to_status: str) -> None:
        allowed = ALLOWED_TRANSITIONS.get(from_status, [])
        if to_status not in allowed:
            raise InvalidStatusTransitionError(from_status, to_status)

    # ── CRUD tâches ───────────────────────────────────────────────────────────

    async def list_tasks(self, filters: TaskFilter) -> TaskListResponse:
        async with self._db.session() as session:
            tasks, total = await self._tasks.list_with_filters(
                session, self.tenant_id, filters
            )
            items = [self._to_summary(t) for t in tasks]
            total_pages = max(1, (total + filters.per_page - 1) // filters.per_page)
            return TaskListResponse(
                items=items,
                total=total,
                page=filters.page,
                per_page=filters.per_page,
                total_pages=total_pages,
            )

    async def get_task(self, task_id: int) -> TaskResponse:
        async with self._db.session() as session:
            task = await self._tasks.get_by_id_for_tenant(
                session,
                task_id,
                self.tenant_id,
                load_relations=True,
            )
            if not task:
                raise TaskNotFoundError(task_id)
            return self._to_response(task)

    async def create_task(self, data: TaskCreate, actor_id: str) -> TaskResponse:
        async with self._db.session() as session:
            async with session.begin():
                task = Task(
                    tenant_id=self.tenant_id,
                    title=data.title,
                    description=data.description,
                    type=data.type,
                    category=data.category,
                    tags=data.tags,
                    project_id=data.project_id,
                    branch_id=data.branch_id,
                    related_module=data.related_module,
                    parent_task_id=data.parent_task_id,
                    assignor_id=data.assignor_id,
                    priority=data.priority,
                    status=TaskStatus.PENDING,
                    start_date=data.start_date,
                    due_date=data.due_date,
                    estimated_hours=data.estimated_hours,
                    steps=(
                        [s.model_dump() for s in data.steps] if data.steps else None
                    ),
                )
                await self._tasks.create(session, task)

                # Assignés
                await self._tasks.replace_assignees(
                    session,
                    task.id,
                    self.tenant_id,
                    [{"user_id": a.user_id, "role": a.role} for a in data.assignees],
                )

                # Watchers : tous les assignés + l'assignor
                watcher_ids = {a.user_id for a in data.assignees}
                watcher_ids.add(data.assignor_id)
                for uid in watcher_ids:
                    session.add(
                        TaskWatcher(
                            task_id=task.id,
                            user_id=uid,
                            tenant_id=self.tenant_id,
                        )
                    )

                # Audit
                await self._activities.log(
                    session,
                    task_id=task.id,
                    tenant_id=self.tenant_id,
                    actor_id=actor_id,
                    action=ActivityAction.CREATED,
                    new_value={
                        "title": task.title,
                        "status": task.status,
                        "priority": task.priority,
                        "assignees": [a.user_id for a in data.assignees],
                    },
                )

            # Recharger avec relations pour la réponse
            task = await self._tasks.get_by_id_for_tenant(
                session,
                task.id,
                self.tenant_id,
                load_relations=True,
            )
            response = self._to_response(task)

        await self._broadcast(
            "TASK_CREATED",
            {"task_id": response.id, "title": response.title},
        )
        await self._pulse.task_created(
            tenant_id=self.tenant_id,
            task_id=response.id,
            title=response.title,
            assignee_ids=[a.user_id for a in response.assignees],
            assignor_id=response.assignor_id,
        )
        return response

    async def update_task(
        self, task_id: int, data: TaskUpdate, actor_id: str
    ) -> TaskResponse:
        due_date_changed: bool = False
        new_due: Optional[datetime] = None
        added_ids: set[str] = set()
        removed_ids: set[str] = set()

        async with self._db.session() as session:
            async with session.begin():
                task = await self._tasks.get_by_id_for_tenant(
                    session,
                    task_id,
                    self.tenant_id,
                    load_relations=True,
                )
                if not task:
                    raise TaskNotFoundError(task_id)

                patch = data.model_dump(exclude_unset=True)
                changed_fields: list[dict] = []

                # Champs scalaires
                scalar_fields = [
                    "title",
                    "description",
                    "type",
                    "category",
                    "tags",
                    "project_id",
                    "branch_id",
                    "related_module",
                    "parent_task_id",
                    "priority",
                    "start_date",
                    "estimated_hours",
                ]
                for field in scalar_fields:
                    if field in patch:
                        old = getattr(task, field)
                        new = patch[field]
                        if old != new:
                            changed_fields.append(
                                {"field": field, "old": old, "new": new}
                            )
                            setattr(task, field, new)

                # due_date — log dédié
                if "due_date" in patch:
                    old_due = task.due_date
                    new_due = patch["due_date"]
                    if old_due != new_due:
                        task.due_date = new_due
                        due_date_changed = True
                        await self._activities.log(
                            session,
                            task_id=task.id,
                            tenant_id=self.tenant_id,
                            actor_id=actor_id,
                            action=ActivityAction.DUE_DATE_CHANGED,
                            field="due_date",
                            old_value={
                                "value": old_due.isoformat() if old_due else None
                            },
                            new_value={
                                "value": new_due.isoformat() if new_due else None
                            },
                        )

                # steps
                if "steps" in patch and patch["steps"] is not None:
                    task.steps = [s.model_dump() for s in data.steps]
                    changed_fields.append(
                        {"field": "steps", "old": None, "new": "updated"}
                    )

                # Assignés
                if "assignees" in patch and patch["assignees"] is not None:
                    old_ids = {a.user_id for a in task.assignees}
                    new_assignees = data.assignees
                    new_ids = {a.user_id for a in new_assignees}

                    await self._tasks.replace_assignees(
                        session,
                        task.id,
                        self.tenant_id,
                        [{"user_id": a.user_id, "role": a.role} for a in new_assignees],
                    )
                    # `replace_assignees` fait un DELETE brut hors ORM — la
                    # collection `task.assignees`, chargée eagerly avant cet
                    # appel, référence encore les anciennes instances
                    # (supprimées en base mais toujours dans l'identity map).
                    # Sans ce `expire`, le `session.add(task)` de
                    # `self._tasks.update()` plus bas tente de re-persister
                    # ces instances mortes → `InvalidRequestError: Instance
                    # has been deleted` — bug non documenté par l'audit,
                    # masqué jusqu'ici par le crash du Constat 1 qui empêchait
                    # ce code de s'exécuter.
                    session.expire(task, ["assignees"])

                    added_ids = new_ids - old_ids
                    removed_ids = old_ids - new_ids

                    if added_ids or removed_ids:
                        await self._activities.log(
                            session,
                            task_id=task.id,
                            tenant_id=self.tenant_id,
                            actor_id=actor_id,
                            action=ActivityAction.REASSIGNED,
                            field="assignees",
                            old_value={"user_ids": list(old_ids)},
                            new_value={
                                "user_ids": list(new_ids),
                                "added": list(added_ids),
                                "removed": list(removed_ids),
                            },
                        )
                        for uid in added_ids:
                            # `TaskWatcher.id` (auto-incrément) est l'unique PK
                            # du modèle — `session.get(Model, {...})` attend un
                            # mapping vers les colonnes de la PK réelle, pas
                            # vers `task_id`/`user_id` (indexés uniques, mais
                            # pas la clé primaire). Levait une erreur SQLAlchemy
                            # à chaque ajout d'assigné (audit xtasks Constat 1).
                            existing = (
                                await session.execute(
                                    select(TaskWatcher).where(
                                        TaskWatcher.task_id == task.id,
                                        TaskWatcher.user_id == uid,
                                    )
                                )
                            ).scalar_one_or_none()
                            if not existing:
                                session.add(
                                    TaskWatcher(
                                        task_id=task.id,
                                        user_id=uid,
                                        tenant_id=self.tenant_id,
                                    )
                                )

                # Log des changements scalaires groupés
                for ch in changed_fields:
                    if ch["field"] == "steps":
                        await self._activities.log(
                            session,
                            task_id=task.id,
                            tenant_id=self.tenant_id,
                            actor_id=actor_id,
                            action=ActivityAction.STEP_UPDATED,
                            field="steps",
                        )
                    else:
                        await self._activities.log(
                            session,
                            task_id=task.id,
                            tenant_id=self.tenant_id,
                            actor_id=actor_id,
                            action=ActivityAction.FIELD_UPDATED,
                            field=ch["field"],
                            old_value={
                                "value": str(ch["old"])
                                if ch["old"] is not None
                                else None
                            },
                            new_value={
                                "value": str(ch["new"])
                                if ch["new"] is not None
                                else None
                            },
                        )

                await self._tasks.update(session, task)

            task = await self._tasks.get_by_id_for_tenant(
                session, task_id, self.tenant_id, load_relations=True
            )
            response = self._to_response(task)
            watcher_ids = [w.user_id for w in task.watchers]

        await self._broadcast("TASK_UPDATED", {"task_id": task_id})

        # Notifications xpulse
        scalar_names = [ch["field"] for ch in changed_fields]
        if scalar_names:
            await self._pulse.task_updated(
                tenant_id=self.tenant_id,
                task_id=task_id,
                title=response.title,
                watcher_ids=watcher_ids,
                actor_id=actor_id,
                changed_fields=scalar_names,
            )
        if due_date_changed:
            await self._pulse.due_date_changed(
                tenant_id=self.tenant_id,
                task_id=task_id,
                title=response.title,
                watcher_ids=watcher_ids,
                actor_id=actor_id,
                new_due_date=new_due.isoformat() if new_due else None,
            )
        if added_ids or removed_ids:
            await self._pulse.task_assigned(
                task_id=task_id,
                title=response.title,
                added_ids=list(added_ids),
                removed_ids=list(removed_ids),
                actor_id=actor_id,
            )
        return response

    async def change_status(
        self,
        task_id: int,
        data: TaskStatusUpdate,
        actor_id: str,
    ) -> TaskResponse:
        async with self._db.session() as session:
            async with session.begin():
                task = await self._tasks.get_by_id_for_tenant(
                    session,
                    task_id,
                    self.tenant_id,
                    load_relations=True,
                )
                if not task:
                    raise TaskNotFoundError(task_id)

                self._validate_transition(task.status, data.status)

                old_status = task.status
                task.status = data.status

                if data.status == TaskStatus.COMPLETED:
                    task.completed_date = datetime.now(timezone.utc)
                    task.progress = 100

                await self._activities.log(
                    session,
                    task_id=task.id,
                    tenant_id=self.tenant_id,
                    actor_id=actor_id,
                    action=ActivityAction.STATUS_CHANGED,
                    field="status",
                    old_value={"value": old_status},
                    new_value={"value": data.status},
                    note=data.reason,
                )
                await self._tasks.update(session, task)

            task = await self._tasks.get_by_id_for_tenant(
                session, task_id, self.tenant_id, load_relations=True
            )
            response = self._to_response(task)
            watcher_ids = [w.user_id for w in task.watchers]

        ws_event = (
            "TASK_COMPLETED" if data.status == TaskStatus.COMPLETED else "TASK_UPDATED"
        )
        await self._broadcast(ws_event, {"task_id": task_id, "status": data.status})
        await self._pulse.status_changed(
            tenant_id=self.tenant_id,
            task_id=task_id,
            title=response.title,
            new_status=data.status,
            watcher_ids=watcher_ids,
            actor_id=actor_id,
        )
        return response

    async def update_progress(
        self,
        task_id: int,
        data: TaskProgressUpdate,
        actor_id: str,
    ) -> TaskResponse:
        async with self._db.session() as session:
            async with session.begin():
                task = await self._tasks.get_by_id_for_tenant(
                    session,
                    task_id,
                    self.tenant_id,
                    load_relations=True,
                )
                if not task:
                    raise TaskNotFoundError(task_id)

                old_progress = task.progress
                old_spent = task.spent_hours

                task.progress = data.progress
                if data.spent_hours is not None:
                    task.spent_hours = data.spent_hours

                await self._activities.log(
                    session,
                    task_id=task.id,
                    tenant_id=self.tenant_id,
                    actor_id=actor_id,
                    action=ActivityAction.PROGRESS_UPDATED,
                    field="progress",
                    old_value={"progress": old_progress, "spent_hours": old_spent},
                    new_value={
                        "progress": data.progress,
                        "spent_hours": task.spent_hours,
                    },
                    note=data.note,
                )
                await self._tasks.update(session, task)

            task = await self._tasks.get_by_id_for_tenant(
                session, task_id, self.tenant_id, load_relations=True
            )
            response = self._to_response(task)

        await self._broadcast(
            "TASK_UPDATED", {"task_id": task_id, "progress": data.progress}
        )
        return response

    async def delete_task(self, task_id: int, actor_id: str) -> dict:
        pulse_title: str = ""
        pulse_watchers: list[str] = []

        async with self._db.session() as session:
            async with session.begin():
                task = await self._tasks.get_by_id_for_tenant(
                    session, task_id, self.tenant_id, load_relations=True
                )
                if not task:
                    raise TaskNotFoundError(task_id)

                pulse_title = task.title
                pulse_watchers = [w.user_id for w in task.watchers]

                # Log avant suppression (CASCADE supprimera les activités)
                await self._activities.log(
                    session,
                    task_id=task.id,
                    tenant_id=self.tenant_id,
                    actor_id=actor_id,
                    action=ActivityAction.DELETED,
                    old_value={"title": task.title, "status": task.status},
                )
                await self._tasks.delete(session, task)

        await self._broadcast("TASK_DELETED", {"task_id": task_id})
        await self._pulse.task_deleted(
            tenant_id=self.tenant_id,
            task_id=task_id,
            title=pulse_title,
            watcher_ids=pulse_watchers,
            actor_id=actor_id,
        )
        return {"deleted": True, "task_id": task_id}

    # ── Assignation ───────────────────────────────────────────────────────────

    async def assign(
        self, task_id: int, user_ids: list[str], actor_id: str, role: str | None = None
    ) -> TaskResponse:
        async with self._db.session() as session:
            async with session.begin():
                task = await self._tasks.get_by_id_for_tenant(
                    session, task_id, self.tenant_id, load_relations=True
                )
                if not task:
                    raise TaskNotFoundError(task_id)
                for uid in user_ids:
                    await self._tasks.add_assignee(
                        session, task_id, uid, self.tenant_id, role=role
                    )
                await self._activities.log(
                    session,
                    task_id=task.id,
                    tenant_id=self.tenant_id,
                    actor_id=actor_id,
                    action=ActivityAction.ASSIGNED,
                    field="assignees",
                    new_value={"user_ids": user_ids},
                )
            task = await self._tasks.get_by_id_for_tenant(
                session, task_id, self.tenant_id, load_relations=True
            )
            response = self._to_response(task)
        await self._broadcast("TASK_UPDATED", {"task_id": task_id})
        return response

    async def unassign(
        self, task_id: int, user_id: str, actor_id: str
    ) -> TaskResponse:
        async with self._db.session() as session:
            async with session.begin():
                task = await self._tasks.get_by_id_for_tenant(
                    session, task_id, self.tenant_id, load_relations=True
                )
                if not task:
                    raise TaskNotFoundError(task_id)
                await self._tasks.remove_assignee(session, task_id, user_id)
                await self._activities.log(
                    session,
                    task_id=task.id,
                    tenant_id=self.tenant_id,
                    actor_id=actor_id,
                    action=ActivityAction.REASSIGNED,
                    field="assignees",
                    old_value={"user_id": user_id},
                )
            task = await self._tasks.get_by_id_for_tenant(
                session, task_id, self.tenant_id, load_relations=True
            )
            response = self._to_response(task)
        await self._broadcast("TASK_UPDATED", {"task_id": task_id})
        return response

    # ── Archivage (par tâche) ─────────────────────────────────────────────────

    async def archive(self, task_id: int, actor_id: str) -> TaskResponse:
        async with self._db.session() as session:
            async with session.begin():
                task = await self._tasks.get_by_id_for_tenant(
                    session, task_id, self.tenant_id, load_relations=True
                )
                if not task:
                    raise TaskNotFoundError(task_id)
                task.is_archived = True
                task.archived_at = datetime.now(timezone.utc)
                task.archived_by = actor_id
                await self._activities.log(
                    session,
                    task_id=task.id,
                    tenant_id=self.tenant_id,
                    actor_id=actor_id,
                    action=ActivityAction.ARCHIVED,
                )
                await self._tasks.update(session, task)
            task = await self._tasks.get_by_id_for_tenant(
                session, task_id, self.tenant_id, load_relations=True
            )
            response = self._to_response(task)
        await self._broadcast("TASK_UPDATED", {"task_id": task_id, "archived": True})
        return response

    # ── Tâches en retard ──────────────────────────────────────────────────────

    async def list_overdue(self) -> list[TaskResponse]:
        async with self._db.session() as session:
            tasks = await self._tasks.get_overdue(session, self.tenant_id)
            return [self._to_response(t) for t in tasks]

    # ── Checklist / étapes (stockées dans la colonne JSON Task.steps) ─────────

    async def list_steps(self, task_id: int) -> list[TaskStep]:
        async with self._db.session() as session:
            task = await self._tasks.get_by_id_for_tenant(
                session, task_id, self.tenant_id
            )
            if not task:
                raise TaskNotFoundError(task_id)
            return self._steps_out(task) or []

    async def add_step(
        self, task_id: int, text: str, order: int, actor_id: str
    ) -> TaskStep:
        import uuid

        async with self._db.session() as session:
            async with session.begin():
                task = await self._tasks.get_by_id_for_tenant(
                    session, task_id, self.tenant_id
                )
                if not task:
                    raise TaskNotFoundError(task_id)
                step = {
                    "id": str(uuid.uuid4()),
                    "text": text,
                    "completed": False,
                    "order": order,
                }
                task.steps = [*(task.steps or []), step]
                await self._activities.log(
                    session,
                    task_id=task.id,
                    tenant_id=self.tenant_id,
                    actor_id=actor_id,
                    action=ActivityAction.STEP_UPDATED,
                    new_value={"added": step["id"]},
                )
                await self._tasks.update(session, task)
        await self._broadcast("TASK_UPDATED", {"task_id": task_id})
        return TaskStep(**step)

    async def toggle_step(
        self, task_id: int, step_id: str, completed: bool, actor_id: str
    ) -> TaskStep:
        async with self._db.session() as session:
            async with session.begin():
                task = await self._tasks.get_by_id_for_tenant(
                    session, task_id, self.tenant_id
                )
                if not task:
                    raise TaskNotFoundError(task_id)
                steps = [dict(s) for s in (task.steps or [])]
                target = next((s for s in steps if s.get("id") == step_id), None)
                if target is None:
                    raise TaskNotFoundError(task_id)
                target["completed"] = completed
                task.steps = steps
                await self._activities.log(
                    session,
                    task_id=task.id,
                    tenant_id=self.tenant_id,
                    actor_id=actor_id,
                    action=ActivityAction.STEP_UPDATED,
                    new_value={"step_id": step_id, "completed": completed},
                )
                await self._tasks.update(session, task)
        await self._broadcast("TASK_UPDATED", {"task_id": task_id})
        return TaskStep(**target)

    async def delete_step(
        self, task_id: int, step_id: str, actor_id: str
    ) -> None:
        async with self._db.session() as session:
            async with session.begin():
                task = await self._tasks.get_by_id_for_tenant(
                    session, task_id, self.tenant_id
                )
                if not task:
                    raise TaskNotFoundError(task_id)
                task.steps = [
                    dict(s) for s in (task.steps or []) if s.get("id") != step_id
                ]
                await self._activities.log(
                    session,
                    task_id=task.id,
                    tenant_id=self.tenant_id,
                    actor_id=actor_id,
                    action=ActivityAction.STEP_UPDATED,
                    old_value={"removed": step_id},
                )
                await self._tasks.update(session, task)
        await self._broadcast("TASK_UPDATED", {"task_id": task_id})

    # ── Commentaires ──────────────────────────────────────────────────────────

    async def list_comments(
        self,
        task_id: int,
        page: int = 1,
        per_page: int = 50,
    ) -> CommentListResponse:
        async with self._db.session() as session:
            task = await self._tasks.get_by_id_for_tenant(
                session, task_id, self.tenant_id
            )
            if not task:
                raise TaskNotFoundError(task_id)

            comments, total = await self._comments.list_for_task(
                session,
                task_id,
                self.tenant_id,
                page=page,
                per_page=per_page,
            )
            return CommentListResponse(
                items=[self._comment_out(c) for c in comments],
                total=total,
            )

    async def add_comment(
        self,
        task_id: int,
        data: CommentCreate,
        actor_id: str,
    ) -> CommentResponse:
        async with self._db.session() as session:
            async with session.begin():
                task = await self._tasks.get_by_id_for_tenant(
                    session, task_id, self.tenant_id
                )
                if not task:
                    raise TaskNotFoundError(task_id)

                comment = TaskComment(
                    task_id=task_id,
                    tenant_id=self.tenant_id,
                    author_id=actor_id,
                    content=data.content,
                )
                await self._comments.create(session, comment)

                await self._activities.log(
                    session,
                    task_id=task_id,
                    tenant_id=self.tenant_id,
                    actor_id=actor_id,
                    action=ActivityAction.COMMENTED,
                    note=str(comment.id),
                )

            response = self._comment_out(comment)
            # Watchers chargés avant fermeture session
            task_with_w = await self._tasks.get_by_id_for_tenant(
                session, task_id, self.tenant_id, load_relations=True
            )
            watcher_ids = [w.user_id for w in task_with_w.watchers] if task_with_w else []
            task_title = task_with_w.title if task_with_w else ""

        await self._broadcast(
            "TASK_COMMENT",
            {"task_id": task_id, "comment_id": comment.id, "author_id": actor_id},
        )
        await self._pulse.comment_added(
            task_id=task_id,
            title=task_title,
            comment_id=comment.id,
            author_id=actor_id,
            watcher_ids=watcher_ids,
        )
        return response

    async def edit_comment(
        self,
        task_id: int,
        comment_id: int,
        data: CommentUpdate,
        actor_id: str,
    ) -> CommentResponse:
        async with self._db.session() as session:
            async with session.begin():
                comment = await self._comments.get_for_task_and_tenant(
                    session, comment_id, task_id, self.tenant_id
                )
                if not comment:
                    raise CommentNotFoundError(comment_id)
                if comment.author_id != actor_id:
                    raise ForbiddenError("Seul l'auteur peut modifier son commentaire")

                comment.content = data.content
                comment.edited_at = datetime.now(timezone.utc)
                await self._comments.update(session, comment)

                await self._activities.log(
                    session,
                    task_id=task_id,
                    tenant_id=self.tenant_id,
                    actor_id=actor_id,
                    action=ActivityAction.COMMENT_EDITED,
                    note=str(comment_id),
                )
            return self._comment_out(comment)

    async def delete_comment(
        self,
        task_id: int,
        comment_id: int,
        actor_id: str,
    ) -> dict:
        async with self._db.session() as session:
            async with session.begin():
                comment = await self._comments.get_for_task_and_tenant(
                    session, comment_id, task_id, self.tenant_id
                )
                if not comment:
                    raise CommentNotFoundError(comment_id)
                if comment.author_id != actor_id:
                    raise ForbiddenError("Seul l'auteur peut supprimer son commentaire")

                await self._comments.soft_delete(session, comment)

                await self._activities.log(
                    session,
                    task_id=task_id,
                    tenant_id=self.tenant_id,
                    actor_id=actor_id,
                    action=ActivityAction.COMMENT_DELETED,
                    note=str(comment_id),
                )
            return {"deleted": True, "comment_id": comment_id}

    # ── Journal d'activité ────────────────────────────────────────────────────

    async def list_activities(
        self,
        task_id: int,
        filters: ActivityFilter,
    ) -> ActivityListResponse:
        async with self._db.session() as session:
            task = await self._tasks.get_by_id_for_tenant(
                session, task_id, self.tenant_id
            )
            if not task:
                raise TaskNotFoundError(task_id)

            activities, total = await self._activities.list_for_task(
                session,
                task_id,
                self.tenant_id,
                actor_id=filters.actor_id,
                action=filters.action,
                field=filters.field,
                after=filters.after,
                before=filters.before,
                page=filters.page,
                per_page=filters.per_page,
            )
            return ActivityListResponse(
                items=[ActivityResponse.model_validate(a) for a in activities],
                total=total,
                page=filters.page,
                per_page=filters.per_page,
            )

    # ── Dashboard ─────────────────────────────────────────────────────────────

    async def get_dashboard(self) -> TaskDashboard:
        async with self._db.session() as session:
            by_status = await self._tasks.count_by_status(session, self.tenant_id)
            by_priority = await self._tasks.count_by_priority(session, self.tenant_id)
            by_project = await self._tasks.count_by_project(session, self.tenant_id)
            time_stats = await self._tasks.time_stats(session, self.tenant_id)
            completed_month = await self._tasks.completed_this_month(
                session, self.tenant_id
            )
            # Auparavant : `count_for_tenant` (total du tenant, non filtré
            # par statut ni par mois), résultat jamais utilisé — le champ
            # retourné reprenait en fait `by_status[CANCELLED]` (total toutes
            # périodes), pas "ce mois-ci" comme son nom l'indique (dette
            # technique xtasks, KPI dashboard trompeur).
            cancelled_month = await self._tasks.cancelled_this_month(
                session, self.tenant_id
            )
            rate = await self._tasks.on_time_completion_rate(session, self.tenant_id)
            workload_rows = await self._tasks.workload_by_assignee(
                session, self.tenant_id
            )
            overdue = await self._tasks.get_overdue(session, self.tenant_id)

        total = sum(by_status.values())
        active = (
            by_status.get(TaskStatus.PENDING, 0)
            + by_status.get(TaskStatus.IN_PROGRESS, 0)
            + by_status.get(TaskStatus.BLOCKED, 0)
        )

        return TaskDashboard(
            total_tasks=total,
            active_tasks=active,
            overdue_tasks=len(overdue),
            completed_this_month=completed_month,
            cancelled_this_month=cancelled_month,
            by_status=TaskStatusBreakdown(
                pending=by_status.get(TaskStatus.PENDING, 0),
                in_progress=by_status.get(TaskStatus.IN_PROGRESS, 0),
                blocked=by_status.get(TaskStatus.BLOCKED, 0),
                completed=by_status.get(TaskStatus.COMPLETED, 0),
                cancelled=by_status.get(TaskStatus.CANCELLED, 0),
            ),
            by_priority=TaskPriorityBreakdown(
                low=by_priority.get("low", 0),
                normal=by_priority.get("normal", 0),
                high=by_priority.get("high", 0),
                critical=by_priority.get("critical", 0),
            ),
            avg_progress=time_stats["avg_progress"],
            total_estimated_hours=time_stats["total_estimated_hours"],
            total_spent_hours=time_stats["total_spent_hours"],
            on_time_completion_rate=rate,
            workload=[UserWorkload(**w) for w in workload_rows],
            tasks_by_project=by_project,
        )

    # ── Helper commentaire ────────────────────────────────────────────────────

    @staticmethod
    def _comment_out(c: TaskComment) -> CommentResponse:
        return CommentResponse(
            id=c.id,
            task_id=c.task_id,
            tenant_id=c.tenant_id,
            author_id=c.author_id,
            content=c.content,
            is_deleted=c.is_deleted,
            edited_at=c.edited_at,
            created_at=c.created_at,
            updated_at=c.updated_at,
        )
