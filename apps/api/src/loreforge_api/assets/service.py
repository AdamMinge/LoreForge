"""GM asset management. Uploads are sanitized before they are stored."""

import hashlib
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from loreforge_api import audit
from loreforge_api.assets.images import InvalidImageError, sanitize_image
from loreforge_api.assets.models import Asset
from loreforge_api.assets.storage import AssetStore
from loreforge_api.campaigns.policy import NOT_FOUND, CampaignAccess, CampaignAction, authorize
from loreforge_api.errors import ApiError


def invalid_image() -> ApiError:
    return ApiError(422, "invalid_image", "The file is not a supported PNG, JPEG or WebP image.")


def asset_too_large() -> ApiError:
    return ApiError(413, "asset_too_large", "The file is larger than the allowed size.")


def create_asset(
    db: Session,
    store: AssetStore,
    access: CampaignAccess,
    actor: uuid.UUID,
    asset_id: uuid.UUID,
    *,
    label: str,
    raw: bytes,
    max_pixels: int,
    request_id: str | None,
) -> Asset:
    """Validates, re-encodes and stores an image under ``asset_id``. The caller commits,
    and on any failure deletes the stored file for ``asset_id``."""
    authorize(access, CampaignAction.MANAGE_ASSETS)
    try:
        image = sanitize_image(raw, max_pixels=max_pixels)
    except InvalidImageError as exc:
        raise invalid_image() from exc
    asset = Asset(
        id=asset_id,
        campaign_id=access.campaign.id,
        label=label,
        media_type=image.media_type,
        byte_size=len(image.data),
        sha256=hashlib.sha256(image.data).digest(),
        width=image.width,
        height=image.height,
        created_by=actor,
    )
    store.write(asset.campaign_id, asset.id, image.data)
    db.add(asset)
    db.flush()
    audit.record(
        db,
        "asset.created",
        actor_account_id=actor,
        request_id=request_id,
        workspace_id=access.campaign.workspace_id,
        campaign_id=access.campaign.id,
        target_type="asset",
        target_id=asset.id,
        details={"media_type": asset.media_type, "byte_size": asset.byte_size},
    )
    return asset


def list_assets(db: Session, access: CampaignAccess) -> list[Asset]:
    authorize(access, CampaignAction.MANAGE_ASSETS)
    return list(
        db.scalars(
            select(Asset)
            .where(Asset.campaign_id == access.campaign.id)
            .order_by(Asset.created_at, Asset.id)
        )
    )


def get_asset(db: Session, access: CampaignAccess, asset_id: uuid.UUID) -> Asset:
    authorize(access, CampaignAction.MANAGE_ASSETS)
    asset = db.scalars(
        select(Asset).where(Asset.id == asset_id, Asset.campaign_id == access.campaign.id)
    ).one_or_none()
    if asset is None:
        raise NOT_FOUND
    return asset
