"""Player-facing (and GM "as published") reads over publication snapshots only.

Nothing here loads a lore row into a result: relation links are resolved to
*publication* IDs and titles from snapshots. Visibility is one SQL predicate,
applied before any count, search or hash, so hidden rows cannot influence output.
"""

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import ColumnElement, Select, and_, exists, false, func, or_, select, true
from sqlalchemy.orm import Session, aliased

from loreforge_api.assets.models import Asset
from loreforge_api.campaigns.policy import (
    NOT_FOUND,
    CampaignAccess,
    CampaignAction,
    CampaignRole,
    authorize,
)
from loreforge_api.lore.models import LoreRelation
from loreforge_api.publication.models import Publication, PublicationAudience
from loreforge_api.publication.service import HandoutContent, content_of

MAX_RESULTS = 200


@dataclass(frozen=True)
class Handout:
    id: uuid.UUID
    content: HandoutContent
    revision: int
    published_at: datetime


@dataclass(frozen=True)
class RelatedLink:
    label: str
    direction: Literal["outgoing", "incoming"]
    handout_id: uuid.UUID
    title: str


def _visible_to(access: CampaignAccess, p: type[Publication]) -> ColumnElement[bool]:
    """The audience predicate, for the Publication entity or an alias of it."""
    base = and_(p.campaign_id == access.campaign.id, p.status == "published")
    if access.role is CampaignRole.GM:
        return base
    if access.membership_id is None:  # pragma: no cover - players always have one
        return false()
    targeted = exists().where(
        PublicationAudience.publication_id == p.id,
        PublicationAudience.membership_id == access.membership_id,
    )
    return and_(base, or_(p.audience == "all_players", targeted))


def _visible(access: CampaignAccess) -> Select[Publication]:
    authorize(access, CampaignAction.VIEW_PUBLISHED)
    return select(Publication).where(_visible_to(access, Publication))


def _handout(p: Publication) -> Handout:
    return Handout(p.id, content_of(p.snapshot, p.asset_id), p.revision, p.published_at)


def feed(db: Session, access: CampaignAccess) -> list[Handout]:
    rows = db.scalars(
        _visible(access)
        .order_by(Publication.published_at.desc(), Publication.id)
        .limit(MAX_RESULTS)
    )
    return [_handout(p) for p in rows]


def etag_of(payload: object) -> str:
    """Strong validator computed only from the caller's own authorized payload."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return '"' + hashlib.sha256(canonical.encode()).hexdigest()[:32] + '"'


def _visible_publication(
    db: Session, access: CampaignAccess, publication_id: uuid.UUID
) -> Publication:
    publication = db.scalars(_visible(access).where(Publication.id == publication_id)).one_or_none()
    if publication is None:
        raise NOT_FOUND  # hidden, unpublished, foreign and missing look identical
    return publication


def get_handout(db: Session, access: CampaignAccess, publication_id: uuid.UUID) -> Handout:
    return _handout(_visible_publication(db, access, publication_id))


def handout_asset(db: Session, access: CampaignAccess, publication_id: uuid.UUID) -> Asset:
    """The image of a publication visible to the caller; 404 if none (same as hidden)."""
    publication = _visible_publication(db, access, publication_id)
    if publication.asset_id is None:
        raise NOT_FOUND
    asset = db.scalars(
        select(Asset).where(
            Asset.id == publication.asset_id, Asset.campaign_id == access.campaign.id
        )
    ).one_or_none()
    if asset is None:  # pragma: no cover - guaranteed by the composite foreign key
        raise NOT_FOUND
    return asset


def search(db: Session, access: CampaignAccess, query: str) -> list[Handout]:
    """Full-text search over snapshot text of *visible* publications only."""
    tsquery = func.plainto_tsquery("simple", query)
    rows = db.scalars(
        _visible(access)
        .where(Publication.search_vector.op("@@")(tsquery))
        .order_by(func.ts_rank(Publication.search_vector, tsquery).desc(), Publication.id)
        .limit(MAX_RESULTS)
    )
    return [_handout(p) for p in rows]


def related(db: Session, access: CampaignAccess, publication_id: uuid.UUID) -> list[RelatedLink]:
    """Player-visible relations whose *other* end is also published to the caller.

    Links point at publication IDs; source entry IDs never leave the server.
    """
    here = _visible_publication(db, access, publication_id)
    other = aliased(Publication)
    links: list[RelatedLink] = []
    directions: tuple[tuple[Literal["outgoing", "incoming"], Any, Any], ...] = (
        ("outgoing", LoreRelation.from_entry_id, LoreRelation.to_entry_id),
        ("incoming", LoreRelation.to_entry_id, LoreRelation.from_entry_id),
    )
    for direction, near, far in directions:
        rows = db.execute(
            select(LoreRelation.label, other.id, other.snapshot)
            .join(
                other, and_(other.source_id == far, other.campaign_id == LoreRelation.campaign_id)
            )
            .where(
                LoreRelation.campaign_id == access.campaign.id,
                LoreRelation.player_visible.is_(true()),
                near == here.source_id,
                _visible_to(access, other),
            )
            .order_by(LoreRelation.label, other.id)
        )
        links += [
            RelatedLink(label, direction, other_id, snapshot["title"])
            for label, other_id, snapshot in rows
        ]
    return links
