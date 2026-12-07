"""What a backup or restore needs from inside the API container (P0-08, ADR-0011).

``python -m loreforge_api.ops.inventory versions`` prints the rules and AI contract
versions a backup was written with. ``... assets`` checks every asset row against the
private asset directory: the file exists with the recorded size and SHA-256. Files without
a row (an upload that had not committed when the dump was taken) are reported as orphans;
they are harmless, since nothing can reach a file without its row.
"""

import hashlib
import json
import sys
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from loreforge_api.ai.prompting import PROMPT_VERSION
from loreforge_api.ai.schema import SCHEMA_VERSION
from loreforge_api.assets.models import Asset
from loreforge_api.config import Settings
from loreforge_api.db import make_engine
from loreforge_api.mechanics.rules import RULES_VERSION


def versions() -> dict[str, str]:
    return {"rules": RULES_VERSION, "ai_schema": SCHEMA_VERSION, "ai_prompt": PROMPT_VERSION}


def check_assets(db: Session, root: Path) -> dict[str, Any]:
    """Asset rows against files under ``root/<campaign>/<asset>``; ids only, no labels."""
    expected: dict[Path, tuple[uuid.UUID, int, bytes]] = {}
    for asset in db.scalars(select(Asset)):
        path = root / str(asset.campaign_id) / str(asset.id)
        expected[path] = (asset.id, asset.byte_size, asset.sha256)
    missing, mismatched = [], []
    for path, (asset_id, size, digest) in sorted(expected.items()):
        if not path.is_file():
            missing.append(str(asset_id))
        elif path.stat().st_size != size or hashlib.sha256(path.read_bytes()).digest() != digest:
            mismatched.append(str(asset_id))
    files = {p for p in root.glob("*/*") if p.is_file()} if root.is_dir() else set()
    orphans = sorted(str(p.relative_to(root)) for p in files - set(expected))
    return {
        "rows": len(expected),
        "verified": len(expected) - len(missing) - len(mismatched),
        "missing": missing,
        "mismatched": mismatched,
        "orphans": orphans,
    }


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - exercised by the drill
    command = (argv if argv is not None else sys.argv[1:] or [""])[0]
    if command == "versions":
        print(json.dumps(versions()))
        return 0
    if command == "assets":
        settings = Settings()
        with Session(make_engine(settings)) as db:
            report = check_assets(db, settings.asset_dir)
        print(json.dumps(report))
        return 1 if report["missing"] or report["mismatched"] else 0
    print("usage: python -m loreforge_api.ops.inventory versions|assets", file=sys.stderr)
    return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
