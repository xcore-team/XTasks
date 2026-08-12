"""Base repository générique pour tous les modèles du plugin tasks."""

from typing import Generic, Optional, TypeVar

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.base import ModelBase

ModelT = TypeVar("ModelT", bound=ModelBase)


class BaseRepository(Generic[ModelT]):
    def __init__(self, model: type[ModelT]) -> None:
        self.model = model

    async def get_by_id(self, session: AsyncSession, id: int) -> Optional[ModelT]:
        result = await session.execute(select(self.model).where(self.model.id == id))
        return result.scalar_one_or_none()

    async def get_by_id_for_tenant(
        self, session: AsyncSession, id: int, tenant_id: str
    ) -> Optional[ModelT]:
        result = await session.execute(
            select(self.model)
            .where(self.model.id == id)
            .where(self.model.tenant_id == tenant_id)
        )
        return result.scalar_one_or_none()

    async def create(self, session: AsyncSession, instance: ModelT) -> ModelT:
        session.add(instance)
        await session.flush()
        await session.refresh(instance)
        return instance

    async def update(self, session: AsyncSession, instance: ModelT) -> ModelT:
        session.add(instance)
        await session.flush()
        await session.refresh(instance)
        return instance

    async def delete(self, session: AsyncSession, instance: ModelT) -> None:
        await session.delete(instance)
        await session.flush()

    async def count_for_tenant(self, session: AsyncSession, tenant_id: str) -> int:
        result = await session.execute(
            select(func.count())
            .select_from(self.model)
            .where(self.model.tenant_id == tenant_id)
        )
        return result.scalar_one()
