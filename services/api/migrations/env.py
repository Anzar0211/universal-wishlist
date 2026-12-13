from logging.config import fileConfig

from alembic import context

import app.models  # noqa: F401 -- register all implemented models with Base.metadata
from app.db.base import Base
from app.db.session import engine

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=engine.url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            version_table_schema=config.attributes.get("version_table_schema"),
        )

        with context.begin_transaction():
            context.run_migrations()


if config.attributes.get("connection") is not None:
    context.configure(
        connection=config.attributes["connection"],
        target_metadata=target_metadata,
        version_table_schema=config.attributes.get("version_table_schema"),
    )
    with context.begin_transaction():
        context.run_migrations()
elif context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
