"""Backup manifests (P0-08, ADR-0011): what a backup contains and how to check it.

Standard library only: ``scripts/backup.sh`` and ``scripts/restore.sh`` run this file
directly on the host (``python3 -I .../manifest.py``), outside any container.

A manifest records the creation time, the database state (Alembic revision and row counts
taken in the **same snapshot** as the dump), the rules and AI contract versions, the
images that wrote the data, the *names* of the configuration keys (never their values),
and the size and SHA-256 of every file. ``verify_manifest`` refuses a backup directory
whose files differ from it in any way.
"""

from __future__ import annotations  # host Python 3.9 (e.g. RHEL 9) must parse this file

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

FORMAT = "loreforge-backup/1"
MANIFEST_NAME = "manifest.json"
FILES = ("database.dump", "assets.tar", "caddy-data.tar")

# One JSON line: the Alembic revision and every public table's row count. Run inside the
# dump's snapshot at backup time, and again after a restore to compare.
ROW_COUNTS_SQL = """\
SELECT json_build_object(
  'alembic_revision', (SELECT version_num FROM alembic_version),
  'row_counts', (
    SELECT coalesce(json_object_agg(t.table_name, t.n ORDER BY t.table_name), '{}'::json)
    FROM (
      SELECT table_name::text AS table_name,
             (xpath('/row/n/text()', query_to_xml(
               format('SELECT count(*) AS n FROM %I.%I', table_schema, table_name),
               false, true, '')))[1]::text::bigint AS n
      FROM information_schema.tables
      WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
    ) AS t
  )
)::text;"""

_ENV_KEY = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def env_keys(path: Path) -> list[str]:
    """The configuration keys an operator must provide again; values are never read out."""
    keys = {m.group(1) for line in path.read_text().splitlines() if (m := _ENV_KEY.match(line))}
    return sorted(keys)


def build_manifest(
    *,
    created_at: str,
    database: dict[str, Any],
    versions: dict[str, str],
    images: dict[str, str],
    config_keys: list[str],
    directory: Path,
) -> dict[str, Any]:
    files = {}
    for name in FILES:
        path = directory / name
        files[name] = {"bytes": path.stat().st_size, "sha256": sha256_file(path)}
    return {
        "format": FORMAT,
        "created_at": created_at,
        "alembic_revision": database["alembic_revision"],
        "row_counts": dict(sorted(database["row_counts"].items())),
        "versions": dict(sorted(versions.items())),
        "images": dict(sorted(images.items())),
        "config_keys": sorted(config_keys),
        "files": files,
    }


def verify_manifest(manifest: dict[str, Any], directory: Path) -> list[str]:
    """Every problem found; empty when the directory is exactly what the manifest lists."""
    if manifest.get("format") != FORMAT:
        return [f"unsupported backup format: {manifest.get('format')!r}"]
    problems = []
    listed = manifest.get("files") or {}
    if sorted(listed) != sorted(FILES):
        return ["the manifest does not list exactly the expected files"]
    for name, expected in sorted(listed.items()):
        path = directory / name
        if not path.is_file() or path.is_symlink():
            problems.append(f"{name}: missing")
        elif path.stat().st_size != expected.get("bytes"):
            problems.append(f"{name}: size differs")
        elif sha256_file(path) != expected.get("sha256"):
            problems.append(f"{name}: checksum differs")
    present = {p.name for p in directory.iterdir()} - {MANIFEST_NAME}
    for extra in sorted(present - set(listed)):
        problems.append(f"{extra}: not in the manifest")
    return problems


def compare_database(manifest: dict[str, Any], restored: dict[str, Any]) -> list[str]:
    """Differences between the backed-up and the restored database state."""
    problems = []
    if restored.get("alembic_revision") != manifest["alembic_revision"]:
        problems.append(
            f"alembic revision {restored.get('alembic_revision')!r} "
            f"!= {manifest['alembic_revision']!r}"
        )
    counts = restored.get("row_counts") or {}
    for table in sorted(set(manifest["row_counts"]) | set(counts)):
        if counts.get(table) != manifest["row_counts"].get(table):
            problems.append(
                f"{table}: {counts.get(table)} rows restored, "
                f"{manifest['row_counts'].get(table)} backed up"
            )
    return problems


def _load(path: str) -> Any:
    return json.loads(Path(path).read_text())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="manifest.py", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("sql", help="print the row-count query")
    build = sub.add_parser("build", help="print a manifest for a staged backup directory")
    build.add_argument("--dir", required=True)
    build.add_argument("--created-at", required=True)
    build.add_argument("--database", required=True, help="JSON from the row-count query")
    build.add_argument("--versions", required=True)
    build.add_argument("--images", required=True)
    build.add_argument("--env-file", required=True, help="read for key names only")
    verify = sub.add_parser("verify", help="check a backup directory against its manifest")
    verify.add_argument("--dir", required=True)
    compare = sub.add_parser("compare", help="compare a restored database with the manifest")
    compare.add_argument("--manifest", required=True)
    compare.add_argument("--database", required=True)
    args = parser.parse_args(argv)

    if args.command == "sql":
        print(ROW_COUNTS_SQL)
        return 0
    if args.command == "build":
        manifest = build_manifest(
            created_at=args.created_at,
            database=_load(args.database),
            versions=_load(args.versions),
            images=_load(args.images),
            config_keys=env_keys(Path(args.env_file)),
            directory=Path(args.dir),
        )
        print(json.dumps(manifest, indent=2))
        return 0
    if args.command == "verify":
        directory = Path(args.dir)
        problems = verify_manifest(_load(str(directory / MANIFEST_NAME)), directory)
    else:
        problems = compare_database(_load(args.manifest), _load(args.database))
    for problem in problems:
        print(f"FAIL {problem}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
