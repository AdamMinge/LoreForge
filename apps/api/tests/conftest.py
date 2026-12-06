import os
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from loreforge_api.config import Settings
from loreforge_api.db import make_engine
from loreforge_api.identity.passwords import PasswordService
from loreforge_api.main import create_app
from loreforge_api.migrations_runtime import alembic_config
from tests.helpers import TEST_ORIGIN
from tests.world import World, build_world


@pytest.fixture
def settings() -> Settings:
    # Unreachable placeholder; tests using this fixture must not touch the database.
    return Settings(
        database_url="postgresql+psycopg://nobody:unused@127.0.0.1:1/none",
        environment="test",
        allowed_origins=[TEST_ORIGIN],
        password_hash_profile="test_fast",
    )


@pytest.fixture
def client(settings: Settings) -> TestClient:
    return TestClient(create_app(settings), headers={"Origin": TEST_ORIGIN})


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


def _url_for(admin_database_url: str, name: str) -> str:
    return make_url(admin_database_url).set(database=name).render_as_string(hide_password=False)


def _create_database(admin_database_url: str, name: str, template: str | None = None) -> None:
    admin = create_engine(admin_database_url, isolation_level="AUTOCOMMIT")
    clause = f' TEMPLATE "{template}"' if template else ""
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"{clause}'))
    admin.dispose()


def _drop_database(admin_database_url: str, name: str) -> None:
    admin = create_engine(admin_database_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()


@pytest.fixture
def empty_database_url(admin_database_url: str) -> Iterator[str]:
    """A freshly created, empty database, dropped after the test."""
    name = f"lf_test_{uuid.uuid4().hex[:12]}"
    _create_database(admin_database_url, name)
    try:
        yield _url_for(admin_database_url, name)
    finally:
        _drop_database(admin_database_url, name)


@pytest.fixture(scope="session")
def migrated_template(admin_database_url: str) -> Iterator[str]:
    """Name of a database migrated to head once per test session; used as a template."""
    name = f"lf_tmpl_{uuid.uuid4().hex[:12]}"
    _create_database(admin_database_url, name)
    command.upgrade(alembic_config(_url_for(admin_database_url, name)), "head")
    try:
        yield name
    finally:
        _drop_database(admin_database_url, name)


@pytest.fixture
def database_url(admin_database_url: str, migrated_template: str) -> Iterator[str]:
    """A fresh database at migration head (cloned from the template), dropped after the test."""
    name = f"lf_test_{uuid.uuid4().hex[:12]}"
    _create_database(admin_database_url, name, template=migrated_template)
    try:
        yield _url_for(admin_database_url, name)
    finally:
        _drop_database(admin_database_url, name)


@pytest.fixture
def asset_dir(tmp_path: Path) -> Path:
    return tmp_path / "assets"


@pytest.fixture
def db_settings(database_url: str, asset_dir: Path) -> Settings:
    return Settings(
        database_url=database_url,
        asset_dir=asset_dir,
        environment="test",
        allowed_origins=[TEST_ORIGIN],
        cookie_secure=False,
        password_hash_profile="test_fast",
    )


@pytest.fixture
def engine(db_settings: Settings) -> Iterator[Engine]:
    eng = make_engine(db_settings)
    try:
        yield eng
    finally:
        eng.dispose()


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    with Session(engine) as session:
        yield session


@pytest.fixture
def app(db_settings: Settings) -> Iterator[FastAPI]:
    application = create_app(db_settings)
    yield application
    application.state.engine.dispose()


@pytest.fixture
def passwords(app: FastAPI) -> PasswordService:
    service: PasswordService = app.state.passwords
    return service


@pytest.fixture
def world(db: Session, db_settings: Settings, passwords: PasswordService) -> World:
    """The synthetic fixture from 10-acceptance.md, built through the real services."""
    built = build_world(db, db_settings, passwords)
    db.commit()
    return built
