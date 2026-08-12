"""
Commandes IPC exposées par le plugin xtasks.

Actions disponibles :
  xtasks.list          — liste paginée des tâches d'un tenant
  xtasks.get           — détail d'une tâche
  xtasks.create        — créer une tâche
  xtasks.update_status — changer le statut (workflow validé)
"""

from __future__ import annotations

from xcore.sdk import action, error, get_logger, ok, schema

logger = get_logger("xtasks.ipc")


class TaskIPCCommands:
    """
    Mixin IPC — inclus dans la classe Plugin via héritage multiple.
    Requiert que self._db soit initialisé (fait dans Plugin.on_load).

    Chaque `TaskService` construit ici passe désormais `ws=self._ws,
    events=self.ctx.events` — auparavant absents, un `xtasks.create`/
    `xtasks.update_status` appelé par un autre plugin ne déclenchait ni
    notification xpulse ni diffusion WS, contrairement au même appel fait
    via HTTP (audit xtasks Constat 6).
    """

    @action("xtasks.list")
    @schema(
        version="1.0",
        input={
            "tenant_id": (str, ...),
            "page": (int, 1),
            "per_page": (int, 20),
            "status": (str, None),
            "priority": (str, None),
            "assignee_id": (str, None),
        },
        type_response="dict",
        unset=False,
    )
    async def _ipc_list(self, payload: dict) -> dict:
        try:
            from .schemas.task import TaskFilter
            from .services.task_service import TaskService

            svc = TaskService(self._db, payload["tenant_id"], ws=self._ws, events=self.ctx.events)
            filters = TaskFilter(
                page=payload.get("page", 1),
                per_page=payload.get("per_page", 20),
                status=payload.get("status"),
                priority=payload.get("priority"),
                assignee_id=payload.get("assignee_id"),
            )
            result = await svc.list_tasks(filters)
            return ok(
                items=[t.model_dump(by_alias=True) for t in result.items],
                total=result.total,
                page=result.page,
                per_page=result.per_page,
                total_pages=result.total_pages,
            )
        except Exception as exc:
            logger.exception("[xtasks] IPC xtasks.list : %s", exc)
            return error(str(exc), code="list_error")

    @action("xtasks.get")
    @schema(
        version="1.0",
        input={"task_id": (int, ...), "tenant_id": (str, ...)},
        type_response="dict",
        unset=False,
    )
    async def _ipc_get(self, payload: dict) -> dict:
        try:
            from .services.task_service import TaskService

            svc = TaskService(self._db, payload["tenant_id"], ws=self._ws, events=self.ctx.events)
            task = await svc.get_task(payload["task_id"])
            return ok(task=task.model_dump(by_alias=True))
        except Exception as exc:
            return error(str(exc), code="not_found")

    @action("xtasks.create")
    @schema(
        version="1.0",
        input={
            "tenant_id": (str, ...),
            "title": (str, ...),
            "assignees": (list, ...),
            "assignor_id": (str, ...),
        },
        type_response="dict",
        unset=False,
    )
    async def _ipc_create(self, payload: dict) -> dict:
        try:
            from .schemas.task import TaskCreate
            from .services.task_service import TaskService

            svc = TaskService(self._db, payload["tenant_id"], ws=self._ws, events=self.ctx.events)
            _reserved = {"tenant_id", "title", "assignees", "assignor_id"}
            body = TaskCreate(
                title=payload["title"],
                assignees=payload["assignees"],
                assignorId=payload["assignor_id"],
                **{k: v for k, v in payload.items() if k not in _reserved},
            )
            task = await svc.create_task(body, actor_id=payload["assignor_id"])
            return ok(task=task.model_dump(by_alias=True))
        except Exception as exc:
            logger.exception("[xtasks] IPC xtasks.create : %s", exc)
            return error(str(exc), code="create_error")

    @action("xtasks.update_status")
    @schema(
        version="1.0",
        input={
            "task_id": (int, ...),
            "tenant_id": (str, ...),
            "status": (str, ...),
            "actor_id": (str, ...),
            "reason": (str, None),
        },
        type_response="dict",
        unset=False,
    )
    async def _ipc_update_status(self, payload: dict) -> dict:
        try:
            from .schemas.task import TaskStatusUpdate
            from .services.task_service import TaskService

            svc = TaskService(self._db, payload["tenant_id"], ws=self._ws, events=self.ctx.events)
            data = TaskStatusUpdate(
                status=payload["status"],
                reason=payload.get("reason"),
            )
            task = await svc.change_status(
                payload["task_id"], data, actor_id=payload["actor_id"]
            )
            return ok(task=task.model_dump(by_alias=True))
        except Exception as exc:
            code = (
                "invalid_transition"
                if "transition" in str(exc).lower()
                else "update_error"
            )
            return error(str(exc), code=code)
