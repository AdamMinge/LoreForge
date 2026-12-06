"""FastAPI glue for idempotent operations: the Operation-Id header, digests and replays."""

import uuid
from typing import Annotated

from fastapi import Depends, Request, Response
from pydantic import BaseModel

from loreforge_api.campaigns.policy import CampaignAccess
from loreforge_api.errors import ApiError
from loreforge_api.operations.models import Operation
from loreforge_api.operations.service import request_digest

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
