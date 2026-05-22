"""
events.py — Définition et publication des événements XCore pour task_manager.

Événements publiés :
    task.created
    task.updated
    task.assigned
    task.completed
    task.overdue
    task.deleted
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from xcore.kernel.events.bus import EventBus

logger = logging.getLogger("xcore.plugin.task_manager.events")

# Noms canoniques des événements
TASK_CREATED   = "task.created"
TASK_UPDATED   = "task.updated"
TASK_ASSIGNED  = "task.assigned"
TASK_COMPLETED = "task.completed"
TASK_OVERDUE   = "task.overdue"
TASK_DELETED   = "task.deleted"
TASK_COMMENTED = "task.commented"
TASK_STATUS_CHANGED = "task.status_changed"


class TaskEventPublisher:
    """
    Publie les événements métier task_manager sur le bus XCore.

    Les autres plugins (notifications, analytics, webhooks) souscrivent
    à ces événements pour réagir de façon découplée.
    """

    def __init__(self, event_bus: "EventBus") -> None:
        self._bus = event_bus

    async def task_created(self, task: Any, created_by: str) -> None:
        await self._emit(TASK_CREATED, {
            "task_id": task.id,
            "title": task.title,
            "priority": task.priority,
            "status": task.status,
            "created_by": created_by,
            "due_date": task.due_date.isoformat() if task.due_date else None,
            "assignees": [a.user_id for a in task.assignees],
            "type": "created"
        })

    async def task_updated(self, task: Any, updated_by: str, changes: dict) -> None:
        await self._emit(TASK_UPDATED, {
            "task_id": task.id,
            "title": task.title,
            "updated_by": updated_by,
            "changes": changes,
            "assignees": [a.user_id for a in task.assignees],
            "type": "updated"
        })

    async def task_assigned(self, task_id: str, user_ids: list[str], assigned_by: str) -> None:
        await self._emit(TASK_ASSIGNED, {
            "task_id": task_id,
            "user_ids": user_ids,
            "assigned_by": assigned_by,
            "type": "assigned"
        })

    async def task_completed(self, task: Any, completed_by: str) -> None:
        await self._emit(TASK_COMPLETED, {
            "task_id": task.id,
            "title": task.title,
            "completed_by": completed_by,
            "completed_at": task.completed_at.isoformat() if task.completed_at else None,
            "assignees": [a.user_id for a in task.assignees],
            "type": "completed"
        })

    async def task_overdue(self, tasks: list[Any]) -> None:
        
        await self._emit(TASK_OVERDUE, {
            "count": len(tasks),
            "task_ids": [t.id for t in tasks],
            "type": "overdue",
            "tasks": [
                {
                    "id": t.id,
                    "title": t.title,
                    "due_date": t.due_date.isoformat() if t.due_date else None,
                    "assignees": [a.user_id for a in t.assignees],
                }
                for t in tasks
            ],
        })

    async def task_deleted(self, task_id: str, deleted_by: str, users:list) -> None:

        await self._emit(TASK_DELETED, {
            "task_id": task_id,
            "deleted_by": deleted_by,
            "assignees": users,
            "type": "deleted"
        })

    async def task_status_changed(
        self, task: Any, old_status: str, new_status: str, changed_by: str, users:list
    ) -> None:
        await self._emit(TASK_STATUS_CHANGED, {
            "task_id": task.id,
            "title": task.title,
            "old_status": old_status,
            "new_status": new_status,
            "changed_by": changed_by,
            "assignees": users,
            "type":"changed_status"
        })

    async def task_commented(self, task_id: str, comment_id: str, user_id: str, users:list) -> None:
        await self._emit(TASK_COMMENTED, {
            "task_id": task_id,
            "comment_id": comment_id,
            "user_id": user_id,
            "assignees": users,
            "type": "commented"
        })

    async def _emit(self, event: str, data: dict) -> None:
        try:

            if data.get('type', None) == "overdue":
                for task in data.get('tasks', []):
                    for a in task.get('assignees', []):
                        await self._bus.emit(
                            "ext.notification.send",
                            {
                                "user_id":a,
                                "event":data,
                                "channel": "task"
                            }
                        )
            
            if data.get('type') == "assigned":
                for u in data.get('user_ids', []):
                    await self._bus.emit(
                        "ext.notification.send",{
                            "user_id":u,
                            "event":data,
                            "channel":"task"
                        }
                    )
            
            for u in data.get('assignees',[]):
                await self._bus.emit(
                    "ext.notification.send",
                    {
                        "user_id":u,
                        "event":data,
                        "channel": "task"
                    }
                )
            logger.debug(f"Event émis : {event}")
        except Exception as e:
            logger.error(f"Erreur émission event '{event}' : {e}")