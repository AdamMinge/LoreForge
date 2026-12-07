"""P0-08 T1: backup manifests and the inventory used by backup and restore (ADR-0011)."""

import ast
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session

from loreforge_api.ai.prompting import PROMPT_VERSION
from loreforge_api.ai.schema import SCHEMA_VERSION
from loreforge_api.assets.models import Asset
from loreforge_api.lore.models import LoreEntry
from loreforge_api.mechanics.rules import RULES_VERSION
from loreforge_api.ops import inventory, manifest
from tests.test_assets import uploaded
from tests.world import World

MANIFEST_PY = Path(manifest.__file__)


def _staged(tmp_path: Path) -> Path:
    staged = tmp_path / "backup"
    staged.mkdir()
    for name, content in zip(manifest.FILES, (b"dump", b"assets", b"ca"), strict=True):
        (staged / name).write_bytes(content * 1000)
    return staged


def _manifest(staged: Path) -> dict[str, object]:
    built = manifest.build_manifest(
        created_at="2026-12-07T12:00:00Z",
        database={"alembic_revision": "0010_ai_job_worker", "row_counts": {"lore": 3, "asset": 1}},
        versions=inventory.versions(),
        images={"api": "sha256:aaa"},
        config_keys=["POSTGRES_PASSWORD", "LOREFORGE_SITE_ADDRESS"],
        directory=staged,
    )
    (staged / manifest.MANIFEST_NAME).write_text(json.dumps(built))
    return built


def _database_state(engine: Engine) -> dict[str, object]:
    with engine.connect() as connection:
        loaded: dict[str, object] = json.loads(
            connection.execute(text(manifest.ROW_COUNTS_SQL)).scalar_one()
        )
    return loaded


def test_the_manifest_records_versions_database_state_keys_and_checksums(tmp_path: Path) -> None:
    staged = _staged(tmp_path)
    built = _manifest(staged)
    assert built["format"] == "loreforge-backup/1"
    assert built["alembic_revision"] == "0010_ai_job_worker"
    assert built["row_counts"] == {"asset": 1, "lore": 3}
    assert built["versions"] == {
        "ai_prompt": PROMPT_VERSION,
        "ai_schema": SCHEMA_VERSION,
        "rules": RULES_VERSION,
    }
    assert built["config_keys"] == ["LOREFORGE_SITE_ADDRESS", "POSTGRES_PASSWORD"]
    files = built["files"]
    assert isinstance(files, dict)
    assert files["database.dump"] == {
        "bytes": 4000,
        "sha256": hashlib.sha256(b"dump" * 1000).hexdigest(),
    }
    assert set(files) == set(manifest.FILES)


def test_an_intact_backup_verifies(tmp_path: Path) -> None:
    staged = _staged(tmp_path)
    _manifest(staged)
    assert (
        manifest.verify_manifest(json.loads((staged / "manifest.json").read_text()), staged) == []
    )


@pytest.mark.parametrize(
    ("tamper", "problem"),
    [
        (
            lambda d: (d / "database.dump").write_bytes(b"dumq" * 1000),
            "database.dump: checksum differs",
        ),
        (lambda d: (d / "assets.tar").write_bytes(b"short"), "assets.tar: size differs"),
        (lambda d: (d / "caddy-data.tar").unlink(), "caddy-data.tar: missing"),
        (
            lambda d: (d / "extra.sql").write_text("DROP TABLE lore;"),
            "extra.sql: not in the manifest",
        ),
    ],
    ids=["changed", "truncated", "missing", "extra"],
)
def test_a_tampered_backup_is_refused(tmp_path: Path, tamper: object, problem: str) -> None:
    staged = _staged(tmp_path)
    built = _manifest(staged)
    tamper(staged)  # type: ignore[operator]
    assert manifest.verify_manifest(built, staged) == [problem]


def test_an_unknown_format_is_refused(tmp_path: Path) -> None:
    staged = _staged(tmp_path)
    built = {**_manifest(staged), "format": "loreforge-backup/99"}
    assert manifest.verify_manifest(built, staged) == [
        "unsupported backup format: 'loreforge-backup/99'"
    ]


def test_config_values_never_reach_the_manifest(tmp_path: Path) -> None:
    env = tmp_path / "prod.env"
    env.write_text(
        "# comment=ignored\nPOSTGRES_PASSWORD=hunter2-SECRET\nexport LOREFORGE_SITE_ADDRESS=x.lan\n"
        "\nNOT A KEY\n"
    )
    assert manifest.env_keys(env) == ["LOREFORGE_SITE_ADDRESS", "POSTGRES_PASSWORD"]


def test_the_row_count_query_matches_the_database(app: FastAPI, world: World, db: Session) -> None:
    uploaded(app, world.campaign_a)
    state = _database_state(app.state.engine)
    counts = state["row_counts"]
    assert isinstance(counts, dict)
    assert counts["lore_entry"] == db.scalar(select(func.count()).select_from(LoreEntry))
    assert counts["asset"] == 1
    assert counts["alembic_version"] == 1
    assert state["alembic_revision"] == db.scalar(text("SELECT version_num FROM alembic_version"))
    assert list(counts) == sorted(counts)


def test_a_restored_database_is_compared_table_by_table() -> None:
    backed_up = {"alembic_revision": "0010", "row_counts": {"lore": 3, "asset": 1}}
    assert manifest.compare_database(backed_up, backed_up) == []
    restored = {"alembic_revision": "0009", "row_counts": {"lore": 2, "asset": 1, "new": 0}}
    assert manifest.compare_database(backed_up, restored) == [
        "alembic revision '0009' != '0010'",
        "lore: 2 rows restored, 3 backed up",
        "new: 0 rows restored, None backed up",
    ]


def test_the_host_cli_runs_with_only_the_standard_library(tmp_path: Path) -> None:
    staged = _staged(tmp_path)
    _manifest(staged)
    run = [sys.executable, "-I", str(MANIFEST_PY)]  # our own file and interpreter
    ok = subprocess.run([*run, "verify", "--dir", str(staged)], capture_output=True, text=True)  # noqa: S603
    assert (ok.returncode, ok.stderr) == (0, "")
    (staged / "assets.tar").write_bytes(b"x" * 6000)
    bad = subprocess.run([*run, "verify", "--dir", str(staged)], capture_output=True, text=True)  # noqa: S603
    assert bad.returncode == 1 and "assets.tar: checksum differs" in bad.stderr
    sql = subprocess.run([*run, "sql"], capture_output=True, text=True, check=True)  # noqa: S603
    assert sql.stdout.strip() == manifest.ROW_COUNTS_SQL


def test_every_asset_row_is_checked_against_its_file(
    app: FastAPI, world: World, db: Session, asset_dir: Path
) -> None:
    first = uploaded(app, world.campaign_a)
    second = uploaded(app, world.campaign_a)
    report = inventory.check_assets(db, asset_dir)
    assert report == {"rows": 2, "verified": 2, "missing": [], "mismatched": [], "orphans": []}

    campaign = str(world.campaign_a)
    damaged = bytearray((asset_dir / campaign / first["id"]).read_bytes())
    damaged[-1] ^= 0xFF  # same size, different content: only the checksum can tell
    (asset_dir / campaign / first["id"]).write_bytes(bytes(damaged))
    (asset_dir / campaign / second["id"]).unlink()
    orphan = asset_dir / campaign / "00000000-0000-0000-0000-000000000000"
    orphan.write_bytes(b"an upload that never committed")
    report = inventory.check_assets(db, asset_dir)
    assert report["verified"] == 0
    assert report["mismatched"] == [first["id"]]
    assert report["missing"] == [second["id"]]
    assert report["orphans"] == [f"{campaign}/00000000-0000-0000-0000-000000000000"]
    assert db.scalar(select(func.count()).select_from(Asset)) == 2


def test_a_symlinked_file_is_refused_even_with_the_right_content(tmp_path: Path) -> None:
    staged = _staged(tmp_path)
    built = _manifest(staged)
    elsewhere = tmp_path / "elsewhere.dump"
    (staged / "database.dump").rename(elsewhere)
    (staged / "database.dump").symlink_to(elsewhere)  # same bytes, but outside the backup
    assert manifest.verify_manifest(built, staged) == ["database.dump: missing"]


def test_the_host_cli_parses_on_older_pythons() -> None:
    # Hosts such as RHEL 9 ship Python 3.9: annotations must not be evaluated at runtime.
    source = MANIFEST_PY.read_text()
    assert "from __future__ import annotations" in source
    ast.parse(source, feature_version=(3, 9))  # and no newer syntax
