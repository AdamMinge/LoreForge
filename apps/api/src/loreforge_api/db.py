"""Database engine construction. PostgreSQL is the single authoritative store."""

from sqlalchemy import Engine, create_engine

from loreforge_api.config import Settings


def make_engine(settings: Settings) -> Engine:
    return create_engine(
        settings.database_url.get_secret_value(),
        pool_pre_ping=True,
        connect_args={
            "connect_timeout": settings.db_connect_timeout_seconds,
            # Bounds every statement so a stalled database cannot pin request threads.
            "options": f"-c statement_timeout={settings.db_statement_timeout_ms}",
        },
    )
