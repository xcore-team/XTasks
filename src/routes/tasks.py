"""Routes principales : CRUD tâches, statut, progression."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from xcore.sdk import require_permission

from ..schemas.query import TaskListQuery
from ..schemas.task import (
    StepCreate,
    StepToggle,
    TaskAssignPayload,
    TaskCreate,
    TaskFilter,
    TaskListResponse,
    TaskProgressUpdate,
    TaskResponse,
    TaskStatusUpdate,
    TaskStep,
    TaskUnassignPayload,
    TaskUpdate,
)
from ..services.exceptions import (
    InvalidStatusTransitionError,
    TaskNotFoundError,
)
from .deps import actor_dep, task_svc

_r = require_permission("xtasks:tasks:read")
_w = require_permission("xtasks:tasks:write")
_d = require_permission("xtasks:tasks:delete")
_404 = HTTPException(status.HTTP_404_NOT_FOUND, detail="Tâche introuvable")


def build_tasks_router(db, ws=None, events=None) -> APIRouter:
    router = APIRouter(tags=["tasks"])

    def _svc(request: Request):
        return task_svc(db, request, ws=ws, events=events)

    @router.get(
        "/",
        response_model=TaskListResponse,
        dependencies=[Depends(_r)],
    )
    async def list_tasks(
        request: Request,
        q: Annotated[TaskListQuery, Depends()],
    ) -> TaskListResponse:
        svc = _svc(request)
        filters = TaskFilter(
            status=q.status,
            priority=q.priority,
            assignee_id=q.assignee_id,
            assignor_id=q.assignor_id,
            project_id=q.project_id,
            branch_id=q.branch_id,
            related_module=q.related_module,
            type=q.type,
            category=q.category,
            overdue_only=q.overdue_only,
            page=q.page,
            per_page=q.per_page,
            sort_by=q.sort_by,
            sort_order=q.sort_order,
        )
        return await svc.list_tasks(filters)

    # ⚠ Déclaré avant "/{task_id}" pour ne pas être capté par le path param int.
    @router.get(
        "/overdue",
        response_model=list[TaskResponse],
        dependencies=[Depends(_r)],
    )
    async def list_overdue(request: Request) -> list[TaskResponse]:
        return await _svc(request).list_overdue()

    @router.post(
        "/",
        response_model=TaskResponse,
        status_code=status.HTTP_201_CREATED,
        dependencies=[Depends(_w)],
    )
    async def create_task(
        request: Request,
        body: TaskCreate,
        actor: str = Depends(actor_dep),
    ) -> TaskResponse:
        return await _svc(request).create_task(body, actor_id=actor)

    @router.get(
        "/{task_id}",
        response_model=TaskResponse,
        dependencies=[Depends(_r)],
    )
    async def get_task(
        task_id: int,
        request: Request,
    ) -> TaskResponse:
        try:
            return await _svc(request).get_task(task_id)
        except TaskNotFoundError:
            raise _404

    @router.patch(
        "/{task_id}",
        response_model=TaskResponse,
        dependencies=[Depends(_w)],
    )
    async def update_task(
        task_id: int,
        request: Request,
        body: TaskUpdate,
        actor: str = Depends(actor_dep),
    ) -> TaskResponse:
        try:
            return await _svc(request).update_task(
                task_id, body, actor_id=actor
            )
        except TaskNotFoundError:
            raise _404

    @router.delete(
        "/{task_id}",
        status_code=status.HTTP_200_OK,
        dependencies=[Depends(_d)],
    )
    async def delete_task(
        task_id: int,
        request: Request,
        actor: str = Depends(actor_dep),
    ) -> dict:
        try:
            await _svc(request).delete_task(task_id, actor_id=actor)
            return {"deleted": True, "task_id": task_id}
        except TaskNotFoundError:
            raise _404

    @router.patch(
        "/{task_id}/status",
        response_model=TaskResponse,
        dependencies=[Depends(_w)],
    )
    async def change_status(
        task_id: int,
        request: Request,
        body: TaskStatusUpdate,
        actor: str = Depends(actor_dep),
    ) -> TaskResponse:
        try:
            return await _svc(request).change_status(
                task_id, body, actor_id=actor
            )
        except TaskNotFoundError:
            raise _404
        except InvalidStatusTransitionError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))

    @router.patch(
        "/{task_id}/progress",
        response_model=TaskResponse,
        dependencies=[Depends(_w)],
    )
    async def update_progress(
        task_id: int,
        request: Request,
        body: TaskProgressUpdate,
        actor: str = Depends(actor_dep),
    ) -> TaskResponse:
        try:
            return await _svc(request).update_progress(
                task_id, body, actor_id=actor
            )
        except TaskNotFoundError:
            raise _404

    # ── Assignation ───────────────────────────────────────────────────────────

    @router.post(
        "/{task_id}/assign",
        response_model=TaskResponse,
        dependencies=[Depends(_w)],
    )
    async def assign(
        task_id: int,
        request: Request,
        body: TaskAssignPayload,
        actor: str = Depends(actor_dep),
    ) -> TaskResponse:
        try:
            return await _svc(request).assign(
                task_id, body.user_ids, actor_id=actor, role=body.role
            )
        except TaskNotFoundError:
            raise _404

    @router.post(
        "/{task_id}/unassign",
        response_model=TaskResponse,
        dependencies=[Depends(_w)],
    )
    async def unassign(
        task_id: int,
        request: Request,
        body: TaskUnassignPayload,
        actor: str = Depends(actor_dep),
    ) -> TaskResponse:
        try:
            return await _svc(request).unassign(
                task_id, body.user_id, actor_id=actor
            )
        except TaskNotFoundError:
            raise _404

    # ── Archivage par tâche ───────────────────────────────────────────────────

    @router.post(
        "/{task_id}/archive",
        response_model=TaskResponse,
        dependencies=[Depends(_w)],
    )
    async def archive(
        task_id: int,
        request: Request,
        actor: str = Depends(actor_dep),
    ) -> TaskResponse:
        try:
            return await _svc(request).archive(task_id, actor_id=actor)
        except TaskNotFoundError:
            raise _404

    # ── Checklist / étapes ────────────────────────────────────────────────────

    @router.get(
        "/{task_id}/steps",
        response_model=list[TaskStep],
        dependencies=[Depends(_r)],
    )
    async def list_steps(task_id: int, request: Request) -> list[TaskStep]:
        try:
            return await _svc(request).list_steps(task_id)
        except TaskNotFoundError:
            raise _404

    @router.post(
        "/{task_id}/steps",
        response_model=TaskStep,
        status_code=status.HTTP_201_CREATED,
        dependencies=[Depends(_w)],
    )
    async def add_step(
        task_id: int,
        request: Request,
        body: StepCreate,
        actor: str = Depends(actor_dep),
    ) -> TaskStep:
        try:
            return await _svc(request).add_step(
                task_id, body.text, body.order, actor_id=actor
            )
        except TaskNotFoundError:
            raise _404

    @router.patch(
        "/{task_id}/steps/{step_id}",
        response_model=TaskStep,
        dependencies=[Depends(_w)],
    )
    async def toggle_step(
        task_id: int,
        step_id: str,
        request: Request,
        body: StepToggle,
        actor: str = Depends(actor_dep),
    ) -> TaskStep:
        try:
            return await _svc(request).toggle_step(
                task_id, step_id, body.completed, actor_id=actor
            )
        except TaskNotFoundError:
            raise _404

    @router.delete(
        "/{task_id}/steps/{step_id}",
        status_code=status.HTTP_200_OK,
        dependencies=[Depends(_w)],
    )
    async def delete_step(
        task_id: int,
        step_id: str,
        request: Request,
        actor: str = Depends(actor_dep),
    ) -> dict:
        try:
            await _svc(request).delete_step(task_id, step_id, actor_id=actor)
            return {"deleted": True, "step_id": step_id}
        except TaskNotFoundError:
            raise _404

    return router
