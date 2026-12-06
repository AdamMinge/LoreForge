import os
import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from loreforge_api.config import Settings
from loreforge_api.main import create_app


@pytest.fixture
def settings() -> Settings:
    # Unreachable placeholder; tests using this fixture must not touch the database.
    return Settings(
        database_url="postgresql+psycopg://nobody:unused@127.0.0.1:1/none", environment="test"
    )


@pytest.fixture
def client(settings: Settings) -> TestClient:
    return TestClient(create_app(settings))


@pytest.fixture(scope="session")
def admin_database_url() -> str:
    url = os.environ.get("LOREFORGE_TEST_ADMIN_DATABASE_URL")
    if not url:
        pytest.fail(
            "LOREFORGE_TEST_ADMIN_DATABASE_URL is not set. Run integration tests via "
            "scripts/test-api.sh, which starts a disposable PostgreSQL.",
            pytrace=False,
        )
    return url


@pytest.fixture
def empty_database_url(admin_database_url: str) -> Iterator[str]:
    """A freshly created, empty database, dropped after the test."""
    name = f"lf_test_{uuid.uuid4().hex[:12]}"
    admin = create_engine(admin_database_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    try:
        yield make_url(admin_database_url).set(database=name).render_as_string(hide_password=False)
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()
