"""FastAPI glue for idempotent operations: the Operation-Id header, digests and replays."""

import re
import uuid
from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Header, Request, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from loreforge_api.campaigns.policy import CampaignAccess
from loreforge_api.errors import ApiError
from loreforge_api.operations.models import Operation
from loreforge_api.operations.service import claim, complete, request_digest

OPERATION_HEADER = "Operation-Id"
REPLAYED_HEADER = "Operation-Replayed"


_CANONICAL_UUID = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE | re.ASCII
)


def operation_key(
    operation_id: Annotated[
        str | None,
        Header(
            alias=OPERATION_HEADER,
            description=(
                "Required on every change: a fresh UUID per user action, reused only to "
                "retry that action. A replay answers with the current state and the "
                "header `Operation-Replayed: true`; a reused ID with a different request "
                "is 409 `operation_id_reused`; a missing or malformed ID is 422 "
                "`operation_id_required`."
            ),
        ),
    ] = None,
) -> uuid.UUID:
    raw = operation_id or ""
    if _CANONICAL_UUID.fullmatch(raw) is None or uuid.UUID(raw).int == 0:
        raise ApiError(
            422,
            "operation_id_required",
            "Send a UUID Operation-Id header with every change (reuse it only to retry).",
        )
    return uuid.UUID(raw)


OperationKey = Annotated[uuid.UUID, Depends(operation_key)]


def digest_of(request: Request, body: BaseModel | None) -> bytes:
    route = request.scope.get("route")
    template = getattr(route, "path_format", request.url.path)
    payload = body.model_dump(mode="json") if body is not None else None
    return request_digest(
        request.method,
        template,
        dict(request.path_params),
        payload,
        request.query_params.multi_items(),
    )


def campaign_scope(access: CampaignAccess) -> str:
    return f"campaign:{access.campaign.id}"


def mark_replayed(response: Response, record: Operation) -> None:
    response.status_code = record.http_status or 200
    response.headers[REPLAYED_HEADER] = "true"


def run_operation[T](
    db: Session,
    request: Request,
    response: Response,
    *,
    actor: uuid.UUID,
    scope: str,
    key: uuid.UUID,
    body: BaseModel | None,
    result_type: str,
    status: int,
    apply: Callable[[uuid.UUID], uuid.UUID | None],
    render: Callable[[uuid.UUID | None, bool], T],
    digest: bytes | None = None,
) -> T:
    """Claim -> (apply + record + commit) once -> render.

    ``apply`` receives the operation row ID and returns the result's ID. ``render`` runs
    after commit for new requests *and* replays, re-loading the result under the
    caller's current access (its second argument says whether the request was new).
    """
    claimed = claim(db, actor, scope, key, digest or digest_of(request, body))
    if claimed.is_new:
        result_id = apply(claimed.record.id)
        complete(db, claimed, result_type=result_type, result_id=result_id, http_status=status)
        db.commit()
    else:
        mark_replayed(response, claimed.record)
        result_id = claimed.record.result_id
    return render(result_id, claimed.is_new)


def account_scope(actor: uuid.UUID) -> str:
    return f"account:{actor}"
