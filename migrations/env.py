"""
env.py — Alembic environment pour le plugin xtasks.

xcore passe la connexion active via context.config.attributes["connection"]
(mode online). Le mode offline utilise sqlalchemy.url depuis alembic.ini.
"""

from alembics import context

from src.models.base import ModelBase
# Import explicite pour que Alembic détecte toutes les tables
from src.models.task import (  # noqa: F401
    Task,
    TaskActivity,
    TaskAssignee,
    TaskComment,
    TaskWatcher,
)

target_metadata = ModelBase.metadata


def run_migrations_offline() -> None:
    url = context.config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = context.config.attributes.get("connection")
    if connectable is None:
        from sqlalchemy import engine_from_config, pool

        connectable = engine_from_config(
            context.config.get_section(context.config.config_ini_section, {}),
            prefix="sqlalchemy.",
            poolclass=pool.NullPool,
        )
        with connectable.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
            )
            with context.begin_transaction():
                context.run_migrations()
    else:
        context.configure(
            connection=connectable,
            target_metadata=target_metadata,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
