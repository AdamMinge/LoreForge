"""Idempotent operation core (02-architecture "API conventions").

``claim`` inserts the operation row *first* in the mutation's transaction. The unique
key (actor, scope, operation_id) serialises duplicates in PostgreSQL: a concurrent twin
blocks on the index until the first transaction ends, then either replays (committed)
or proceeds (rolled back). A failed request rolls its claim back with everything else.
"""

import hashlib
import json
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from loreforge_api.db import new_id
from loreforge_api.errors import ApiError
from loreforge_api.operations.models import Operation


def request_digest(
    method: str,
    route: str,
    path_params: dict[str, Any],
    body: Any,
    query: Iterable[tuple[str, str]] = (),
) -> bytes:
    """SHA-256 over a canonical JSON form of everything that defines the request."""
    canonical = json.dumps(
        {
            "method": method.upper(),
            "route": route,
            "path": {k: str(v) for k, v in path_params.items()},
            "query": sorted(query),
            "body": body,
        },
        sort_keys=True,
        separators=(",", ":"),
        default=str,
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode()).digest()


@dataclass(frozen=True)
class Claim:
    record: Operation
    is_new: bool  # False: an earlier identical request already committed -> replay


def operation_id_reused() -> ApiError:
    return ApiError(
        409,
        "operation_id_reused",
        "This operation ID was already used for a different request.",
    )


def claim(
    db: Session, actor: uuid.UUID, scope: str, operation_id: uuid.UUID, digest: bytes
) -> Claim:
    inserted = db.scalar(
        insert(Operation)
        .values(
            id=new_id(),
            operation_id=operation_id,
            actor_account_id=actor,
            scope=scope,
            request_digest=digest,
        )
        .on_conflict_do_nothing(index_elements=["actor_account_id", "scope", "operation_id"])
        .returning(Operation.id)
    )
    if inserted is not None:
        return Claim(db.get_one(Operation, inserted), is_new=True)
    existing = db.scalars(
        select(Operation).where(
            Operation.actor_account_id == actor,
            Operation.scope == scope,
            Operation.operation_id == operation_id,
        )
    ).one()
    if existing.request_digest != digest:
        raise operation_id_reused()
    return Claim(existing, is_new=False)


def complete(
    db: Session,
    claimed: Claim,
    *,
    result_type: str,
    result_id: uuid.UUID | None,
    http_status: int,
) -> None:
    """Records what the operation produced, in the same transaction as the mutation."""
    record = claimed.record
    record.result_type = result_type
    record.result_id = result_id
    record.http_status = http_status
    db.flush()
