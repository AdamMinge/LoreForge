"""Alembic environment for the packaged migrations."""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine

from loreforge_api import models as _models  # noqa: F401  (registers all tables)
from loreforge_api.db import Base

config = context.config
if config.config_file_name is not None:  # CLI run: use alembic.ini logging (no URL logged)
    fileConfig(config.config_file_name, disable_existing_loggers=False)
target_metadata = Base.metadata


def _database_url() -> str:
    url = config.attributes.get("database_url")
    if url:
        return str(url)
    from loreforge_api.config import Settings

    return Settings().database_url.get_secret_value()


def run_migrations_offline() -> None:
    context.configure(url=_database_url(), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_database_url())
    try:
        with engine.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                transaction_per_migration=True,
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
