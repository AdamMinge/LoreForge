import logging
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text

from loreforge_api.config import Settings
from loreforge_api.db import make_engine
from loreforge_api.main import create_app
from loreforge_api.migrations_runtime import alembic_config, migration_status


def _settings(url: str) -> Settings:
    return Settings(database_url=url, environment="test", db_connect_timeout_seconds=2)


def test_upgrade_from_empty_database_reaches_head(empty_database_url: str) -> None:
    engine = make_engine(_settings(empty_database_url))
    assert migration_status(engine) == "pending"
    command.upgrade(alembic_config(empty_database_url), "head")
    assert migration_status(engine) == "current"
    engine.dispose()


def test_downgrade_to_base_and_upgrade_again(empty_database_url: str) -> None:
    engine = make_engine(_settings(empty_database_url))
    config = alembic_config(empty_database_url)
    command.upgrade(config, "head")
    command.downgrade(config, "base")
    assert migration_status(engine) == "pending"
    command.upgrade(config, "head")
    assert migration_status(engine) == "current"
    engine.dispose()


def test_unknown_database_revision_is_reported(empty_database_url: str) -> None:
    """E.g. a backup taken by newer code restored under older code."""
    engine = make_engine(_settings(empty_database_url))
    command.upgrade(alembic_config(empty_database_url), "head")
    with engine.begin() as conn:
        conn.execute(text("UPDATE alembic_version SET version_num = 'from_the_future'"))
    assert migration_status(engine) == "unknown_revision"
    engine.dispose()


def test_ready_reports_pending_migrations_on_empty_database(empty_database_url: str) -> None:
    with TestClient(create_app(_settings(empty_database_url))) as client:
        response = client.get("/api/v1/ready")
    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "checks": {"database": "ok", "migrations": "pending"},
    }


def test_ready_ok_after_upgrade(empty_database_url: str) -> None:
    command.upgrade(alembic_config(empty_database_url), "head")
    with TestClient(create_app(_settings(empty_database_url))) as client:
        response = client.get("/api/v1/ready")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "checks": {"database": "ok", "migrations": "current"},
    }
    assert response.headers["cache-control"] == "no-store"


def test_ready_reports_unavailable_database_without_leaking_dsn(
    caplog: pytest.LogCaptureFixture,
) -> None:
    url = "postgresql+psycopg://lf_user:sup3r-s3cret@127.0.0.1:1/lf_private_db"
    with caplog.at_level(logging.DEBUG), TestClient(create_app(_settings(url))) as client:
        response = client.get("/api/v1/ready")
    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "checks": {"database": "unavailable", "migrations": "unknown"},
    }
    for leaked in ("sup3r-s3cret", "lf_user", "lf_private_db", "127.0.0.1"):
        assert leaked not in response.text
        assert leaked not in caplog.text


def test_cli_config_upgrades_using_env_database_url(
    empty_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The path used by the compose `migrate` service: alembic.ini + LOREFORGE_DATABASE_URL."""
    monkeypatch.setenv("LOREFORGE_DATABASE_URL", empty_database_url)
    ini = Path(__file__).resolve().parents[1] / "alembic.ini"
    command.upgrade(Config(str(ini)), "head")
    engine = make_engine(_settings(empty_database_url))
    assert migration_status(engine) == "current"
    engine.dispose()


def test_connections_have_a_statement_timeout(empty_database_url: str) -> None:
    engine = make_engine(_settings(empty_database_url))
    with engine.connect() as conn:
        assert conn.execute(text("SHOW statement_timeout")).scalar_one() == "15s"
    engine.dispose()


def test_ready_distinguishes_query_errors_from_unreachable_database(
    empty_database_url: str,
) -> None:
    engine = make_engine(_settings(empty_database_url))
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE alembic_version (unexpected integer)"))
    engine.dispose()
    with TestClient(create_app(_settings(empty_database_url))) as client:
        response = client.get("/api/v1/ready")
    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "checks": {"database": "error", "migrations": "unknown"},
    }
    assert "unexpected" not in response.text


def test_existing_lore_gets_a_baseline_revision(empty_database_url: str) -> None:
    """0004 records each existing entry's current state; earlier states are not invented."""
    config = alembic_config(empty_database_url)
    command.upgrade(config, "0003_lore_publication_assets")
    engine = make_engine(_settings(empty_database_url))
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    """
                    WITH a AS (
                        INSERT INTO account (id, email, email_normalized, display_name,
                                             password_hash)
                        VALUES (gen_random_uuid(), 'gm@x.test', 'gm@x.test', 'GM', 'h')
                        RETURNING id),
                    w AS (
                        INSERT INTO workspace (id, owner_account_id, name)
                        SELECT gen_random_uuid(), id, 'W' FROM a RETURNING id),
                    c AS (
                        INSERT INTO campaign (id, workspace_id, name)
                        SELECT gen_random_uuid(), id, 'C' FROM w RETURNING id)
                    INSERT INTO lore_entry (id, campaign_id, title, gm_secret, revision)
                    SELECT gen_random_uuid(), id, 'Mill', 'secret', 3 FROM c
                    """
                )
            )
        command.upgrade(config, "head")
        with engine.connect() as conn:
            rows = conn.execute(
                text("SELECT kind, revision, title, gm_secret FROM lore_entry_revision")
            ).all()
        assert [tuple(r) for r in rows] == [("baseline", 3, "Mill", "secret")]
    finally:
        engine.dispose()
