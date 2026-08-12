"""Base déclarative et mixins partagés pour tous les modèles du plugin tasks."""

from datetime import datetime

from sqlalchemy import DateTime, Integer, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.sql import func


class ModelBase(DeclarativeBase):
    """Base commune : PK auto-incrémentée + timestamps d'audit."""

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class TenantMixin:
    """
    Isolation multi-tenant.

    tenant_id est toujours fourni par le contexte d'authentification (request.state),
    jamais accepté depuis le payload client. Indexé pour filtrage systématique.
    """

    tenant_id: Mapped[str] = mapped_column(
        String(36),
        nullable=False,
        index=True,
    )
