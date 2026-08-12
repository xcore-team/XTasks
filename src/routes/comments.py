"""Routes commentaires d'une tâche."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from xcore.sdk import require_permission

from ..schemas.comment import (
    CommentCreate,
    CommentListResponse,
    CommentResponse,
    CommentUpdate,
)
from ..schemas.query import CommentListQuery
from ..services.exceptions import (
    CommentNotFoundError,
    ForbiddenError,
    TaskNotFoundError,
)
from .deps import actor_dep, task_svc

_r = Depends(require_permission("xtasks:tasks:read"))
_w = Depends(require_permission("xtasks:tasks:write"))
_404t = HTTPException(status.HTTP_404_NOT_FOUND, detail="Tâche introuvable")
_404c = HTTPException(status.HTTP_404_NOT_FOUND, detail="Commentaire introuvable")
_403 = HTTPException(
    status.HTTP_403_FORBIDDEN,
    detail="Seul l'auteur peut modifier ce commentaire",
)


def build_comments_router(db, ws=None, events=None) -> APIRouter:
    router = APIRouter(
        prefix="/{task_id}/comments",
        tags=["task-comments"],
    )

    def _svc(request: Request):
        return task_svc(db, request, ws=ws, events=events)

    @router.get("/", response_model=CommentListResponse, dependencies=[_r])
    async def list_comments(
        task_id: int,
        request: Request,
        q: Annotated[CommentListQuery, Depends()],
    ) -> CommentListResponse:
        try:
            return await _svc(request).list_comments(
                task_id, page=q.page, per_page=q.per_page
            )
        except TaskNotFoundError:
            raise _404t

    @router.post(
        "/",
        response_model=CommentResponse,
        status_code=status.HTTP_201_CREATED,
        dependencies=[_w],
    )
    async def add_comment(
        task_id: int,
        request: Request,
        body: CommentCreate,
        actor: str = Depends(actor_dep),
    ) -> CommentResponse:
        try:
            return await _svc(request).add_comment(
                task_id, body, actor_id=actor
            )
        except TaskNotFoundError:
            raise _404t

    @router.patch(
        "/{comment_id}",
        response_model=CommentResponse,
        dependencies=[_w],
    )
    async def edit_comment(
        task_id: int,
        comment_id: int,
        request: Request,
        body: CommentUpdate,
        actor: str = Depends(actor_dep),
    ) -> CommentResponse:
        try:
            return await _svc(request).edit_comment(
                task_id, comment_id, body, actor_id=actor
            )
        except TaskNotFoundError:
            raise _404t
        except CommentNotFoundError:
            raise _404c
        except ForbiddenError:
            raise _403

    @router.delete(
        "/{comment_id}",
        status_code=status.HTTP_200_OK,
        dependencies=[_w],
    )
    async def delete_comment(
        task_id: int,
        comment_id: int,
        request: Request,
        actor: str = Depends(actor_dep),
    ) -> dict:
        try:
            await _svc(request).delete_comment(
                task_id, comment_id, actor_id=actor
            )
            return {"deleted": True, "comment_id": comment_id}
        except CommentNotFoundError:
            raise _404c
        except ForbiddenError:
            raise _403

    return router
