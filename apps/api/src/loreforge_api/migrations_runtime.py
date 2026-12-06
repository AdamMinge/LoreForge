"""Programmatic access to the Alembic migration chain shipped inside the package."""

from pathlib import Path
from typing import Literal

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine

MIGRATIONS_DIR = Path(__file__).parent / "migrations"

MigrationStatus = Literal["current", "pending", "unknown_revision"]


def alembic_config(database_url: str | None = None) -> Config:
    """Alembic config for the packaged migrations.

    The URL is passed through ``attributes`` rather than the ini option so that
    credentials are never subject to configparser interpolation or written out.
    Without a URL, ``env.py`` reads it from ``Settings``.
    """
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    if database_url is not None:
        config.attributes["database_url"] = database_url
    return config


def migration_status(engine: Engine) -> MigrationStatus:
    """Compare the database's applied revision(s) with the code's head(s).

    Raises ``sqlalchemy.exc.SQLAlchemyError`` if the database is unreachable.
    """
    script = ScriptDirectory.from_config(alembic_config())
    heads = set(script.get_heads())
    with engine.connect() as conn:
        applied = set(MigrationContext.configure(conn).get_current_heads())
    if applied == heads:
        return "current"
    known = {rev.revision for rev in script.walk_revisions()}
    if not applied <= known:
        return "unknown_revision"
    return "pending"
