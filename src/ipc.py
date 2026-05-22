from __future__ import annotations
from xcore.sdk import AutoDispatchMixin, action, ok

class Ipc(AutoDispatchMixin):

    @action('ping')
    async def _ping(self, payload:dict):return ok(msg="service working")

    @action('task.create')
    async def _create_task(self,payload:dict):
        from .schemas import TaskCreate
        task = await self._service.create_task(
            TaskCreate(**payload.get("data", {})), 
            payload.get('user_id', "Administration")
            )
        
        return ok(result=task.model_dump())

    @action('task.get')
    async def _get_task(self, payload:dict):
        
        task = await self._service.get_task(
            task_id=payload['task_id'],
            user=payload.get('users', {}),
            user_id=payload.get('user_id', "Administration")
        )

        return ok(result=task.model_dump())

    @action('change.status')
    async def _task_change_status_alias(self, payload:dict):
        return await self._task_change_status(payload)
    
    @action('task.change.status')
    async def _task_change_status(self, payload:dict):
        from .schemas import TaskStatusUpdate, TaskStatus
        updated = await self._service.change_status(
            payload["task_id"],
            TaskStatusUpdate(status=TaskStatus(payload["status"])),
            payload.get('user', {}),
            payload.get('user_id', "Administration"),
        )
        
        return ok(result=updated.model_dump())

    @action('assign')
    async def _assign_task_alias(self, payload:dict):
        return await self._asign_task(payload)

    @action('task.asign')
    async def _asign_task(self, payload:dict):

        from .schemas import AssignPayload
        data = await self._service.assign_users(
            payload["task_id"],
            AssignPayload(user_ids=payload["user_ids"]),
            payload.get('user', {}),
            payload.get('user_id', "Administration"),
        )
        return ok(result=data)

    @action('state')
    async def _get_state_alias(self, payload:dict):
        return await self._get_state(payload)
    
    @action('task.state')
    async def _get_state(self, payload:dict):
        stats = await self._service.get_dashboard(payload.get('user', {}), payload.get('user_id', 'aAdministration'))
        return ok(result=stats.model_dump())

    @action('archive')
    async def _task_archive_alias(self,payload:dict):
        return await self._task_archive(payload)
    
    @action('task.archive')
    async def _task_archive(self,payload:dict):
        task = await self._service.archive_task(
            payload["task_id"], payload.get('user',{}), payload.get('user_id', 'Administration')
        )
        return ok(result=task.model_dump())

    @action('overdue')
    async def _task_overdue_alias(self, payload:dict):
        return await self._task_overdue(payload)
    
    @action('task.overdue')
    async def _task_overdue(self, payload:dict):
        await self._service.check_and_notify_overdue()
        return ok(result={
            "msg":"Vérification overdue effectuée"
        })