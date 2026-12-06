"""FastAPI glue for idempotent operations: the Operation-Id header, digests and replays."""

import uuid
from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Request, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from loreforge_api.campaigns.policy import CampaignAccess
from loreforge_api.errors import ApiError
from loreforge_api.operations.models import Operation
from loreforge_api.operations.service import claim, complete, request_digest

OPERATION_HEADER = "Operation-Id"
REPLAYED_HEADER = "Operation-Replayed"


def operation_key(request: Request) -> uuid.UUID:
    raw = request.headers.get(OPERATION_HEADER, "")
    try:
        return uuid.UUID(raw)
    except ValueError:
        raise ApiError(
            422,
            "operation_id_required",
            "Send a UUID Operation-Id header with every change (reuse it only to retry).",
        ) from None


OperationKey = Annotated[uuid.UUID, Depends(operation_key)]


def digest_of(request: Request, body: BaseModel | None) -> bytes:
    route = request.scope.get("route")
    template = getattr(route, "path_format", request.url.path)
    payload = body.model_dump(mode="json") if body is not None else None
    return request_digest(request.method, template, dict(request.path_params), payload)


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
