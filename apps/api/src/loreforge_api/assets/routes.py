"""GM asset endpoints (upload, list, raw fetch) and the hardened image response."""

import hashlib
import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from loreforge_api.assets import service
from loreforge_api.assets.models import Asset
from loreforge_api.assets.storage import AssetStore
from loreforge_api.campaigns.policy import CampaignAction, authorize
from loreforge_api.campaigns.routes import Access
from loreforge_api.db import new_id
from loreforge_api.operations.http import OperationKey, campaign_scope, run_operation
from loreforge_api.operations.service import request_digest
from loreforge_api.security import CurrentActor, DbSession, request_id, settings_of

router = APIRouter(tags=["assets"])

_EXTENSIONS = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}


class GmAssetView(BaseModel):
    id: uuid.UUID
    label: str
    media_type: str
    byte_size: int
    width: int
    height: int
    created_at: datetime


def _view(asset: Asset) -> GmAssetView:
    return GmAssetView(
        id=asset.id,
        label=asset.label,
        media_type=asset.media_type,
        byte_size=asset.byte_size,
        width=asset.width,
        height=asset.height,
        created_at=asset.created_at,
    )


def store_of(request: Request) -> AssetStore:
    store: AssetStore = request.app.state.asset_store
    return store


def image_response(store: AssetStore, asset: Asset) -> Response:
    """Serves stored, re-encoded bytes. The type comes from our own sniffing at upload."""
    return Response(
        content=store.read(asset.campaign_id, asset.id),
        media_type=asset.media_type,
        headers={
            "Content-Disposition": f'inline; filename="image.{_EXTENSIONS[asset.media_type]}"',
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "Cross-Origin-Resource-Policy": "same-origin",
        },
    )


async def _read_capped(request: Request, limit: int) -> bytes:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise service.asset_too_large()
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise service.asset_too_large()
        chunks.append(chunk)
    return b"".join(chunks)


@router.post(
    "/campaigns/{campaign_id}/assets",
    status_code=201,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "image/png": {"schema": {"type": "string", "format": "binary"}},
                "image/jpeg": {"schema": {"type": "string", "format": "binary"}},
                "image/webp": {"schema": {"type": "string", "format": "binary"}},
            },
        }
    },
)
async def upload_asset(
    request: Request,
    response: Response,
    access: Access,
    actor: CurrentActor,
    db: DbSession,
    key: OperationKey,  # after the session checks: anonymous callers get 401, not 422
    label: Annotated[str, Query(min_length=1, max_length=200)],
) -> GmAssetView:
    """Raw image body (PNG, JPEG or WebP; the declared Content-Type is not trusted)."""
    authorize(access, CampaignAction.MANAGE_ASSETS)  # before reading up to asset_max_bytes
    settings = settings_of(request)
    store = store_of(request)
    # Return the pooled connection while a (possibly slow) client streams the body.
    await run_in_threadpool(db.rollback)
    raw = await _read_capped(request, settings.asset_max_bytes)
    asset_id = new_id()
    digest = request_digest(
        "POST",
        "/campaigns/{campaign_id}/assets",
        dict(request.path_params),
        {"label": label, "sha256": hashlib.sha256(raw).hexdigest()},
    )

    def apply(operation: uuid.UUID) -> uuid.UUID:
        return service.create_asset(
            db,
            store,
            access,
            actor.account_id,
            asset_id,
            label=label,
            raw=raw,
            max_pixels=settings.asset_max_pixels,
            request_id=request_id(request),
        ).id

    def render(result_id: uuid.UUID | None, _new: bool) -> GmAssetView:
        return _view(service.get_asset(db, access, result_id or asset_id))

    def create() -> GmAssetView:
        try:
            return run_operation(
                db,
                request,
                response,
                actor=actor.account_id,
                scope=campaign_scope(access),
                key=key,
                body=None,
                digest=digest,
                result_type="asset",
                status=201,
                apply=apply,
                render=render,
            )
        except BaseException:
            db.rollback()
            # Remove the file only if its row was never committed (a failure after commit,
            # e.g. while rendering, must not orphan a committed asset).
            if db.get(Asset, asset_id) is None:
                store.delete(access.campaign.id, asset_id)
            raise

    return await run_in_threadpool(create)


@router.get("/campaigns/{campaign_id}/assets")
def list_assets(access: Access, db: DbSession) -> list[GmAssetView]:
    return [_view(a) for a in service.list_assets(db, access)]


@router.get(
    "/campaigns/{campaign_id}/assets/{asset_id}/content",
    response_class=Response,
    responses={200: {"content": {"image/*": {}}}},
)
def asset_content(asset_id: uuid.UUID, request: Request, access: Access, db: DbSession) -> Response:
    return image_response(store_of(request), service.get_asset(db, access, asset_id))
