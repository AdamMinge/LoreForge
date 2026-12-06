"""GM publication management: explicit, previewable snapshots for an explicit audience.

A snapshot holds only allowlisted fields copied at publish time. Private source
edits never touch it; the GM republishes deliberately. Callers own the transaction.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from sqlalchemy import delete, exists, select
from sqlalchemy.orm import Session

from loreforge_api import audit
from loreforge_api.assets.models import Asset
from loreforge_api.campaigns.models import Membership
from loreforge_api.campaigns.policy import NOT_FOUND, CampaignAccess, CampaignAction, authorize
from loreforge_api.errors import ApiError
from loreforge_api.lore.models import LoreEntry
from loreforge_api.lore.service import get_entry, revision_conflict
from loreforge_api.publication.models import Publication, PublicationAudience

PublishableField = Literal["summary", "body"]
Audience = Literal["all_players", "selected"]
# Field order is fixed so snapshots and search text are deterministic. "title" is always
# published; "gm_secret" is never publishable (it is not in this allowlist at all).
_SNAPSHOT_ORDER: tuple[str, ...] = ("title", "summary", "body")
_PUBLISHABLE_ORDER: tuple[PublishableField, ...] = ("summary", "body")
MAX_AUDIENCE = 100


@dataclass(frozen=True)
class PublishSpec:
    expected_source_revision: int  # the source revision the GM previewed
    fields: frozenset[PublishableField]
    audience: Audience
    membership_ids: tuple[uuid.UUID, ...]
    asset_id: uuid.UUID | None


@dataclass(frozen=True)
class HandoutContent:
    """The player-facing content of a publication: exactly what a player can receive."""

    title: str
    summary: str | None
    body: str | None
    has_asset: bool


@dataclass(frozen=True)
class GmPublicationItem:
    publication: Publication
    membership_ids: list[uuid.UUID]
    source_title: str
    stale: bool

    @property
    def content(self) -> HandoutContent:
        return content_of(self.publication.snapshot, self.publication.asset_id)

    @property
    def fields(self) -> list[PublishableField]:
        return [f for f in _PUBLISHABLE_ORDER if f in self.publication.snapshot]


def _invalid_audience() -> ApiError:
    return ApiError(
        422,
        "invalid_audience",
        "Choose all players, or one or more active members of this campaign.",
    )


def _previewed_source(
    db: Session, access: CampaignAccess, source_id: uuid.UUID, spec: PublishSpec
) -> LoreEntry:
    """The source, provided it is still exactly the revision the GM previewed (07-ux)."""
    entry = get_entry(db, access, source_id)
    if entry.revision != spec.expected_source_revision:
        raise ApiError(
            409,
            "source_changed",
            "The source changed since you previewed it. Preview again before publishing.",
        )
    return entry


def snapshot_of(entry: LoreEntry, fields: frozenset[PublishableField]) -> dict[str, str]:
    values = {"title": entry.title, "summary": entry.summary, "body": entry.body}
    return {f: values[f] for f in _SNAPSHOT_ORDER if f == "title" or f in fields}


def search_text_of(snapshot: dict[str, str]) -> str:
    return "\n".join(snapshot[f] for f in _SNAPSHOT_ORDER if f in snapshot)


def content_of(snapshot: dict[str, str], asset_id: uuid.UUID | None) -> HandoutContent:
    return HandoutContent(
        title=snapshot["title"],
        summary=snapshot.get("summary"),
        body=snapshot.get("body"),
        has_asset=asset_id is not None,
    )


def _audience_members(
    db: Session, access: CampaignAccess, audience: Audience, membership_ids: tuple[uuid.UUID, ...]
) -> list[uuid.UUID]:
    """Validated, de-duplicated audience. Locks the memberships (shared) so a concurrent
    revocation waits for this transaction and then removes them from the audience."""
    wanted = sorted(set(membership_ids))
    if audience == "all_players":
        if wanted:
            raise _invalid_audience()
        return []
    if not wanted or len(wanted) > MAX_AUDIENCE:
        raise _invalid_audience()
    active = db.scalars(
        select(Membership.id)
        .where(
            Membership.campaign_id == access.campaign.id,
            Membership.status == "active",
            Membership.id.in_(wanted),
        )
        .with_for_update(read=True)
    ).all()
    if len(active) != len(wanted):
        raise _invalid_audience()
    return wanted


def _check_asset(db: Session, access: CampaignAccess, asset_id: uuid.UUID | None) -> None:
    if asset_id is None:
        return
    found = db.scalar(
        select(exists().where(Asset.id == asset_id, Asset.campaign_id == access.campaign.id))
    )
    if not found:
        raise ApiError(422, "invalid_asset", "The selected image does not exist in this campaign.")


def _replace_audience(
    db: Session, publication: Publication, membership_ids: list[uuid.UUID]
) -> None:
    db.execute(
        delete(PublicationAudience).where(PublicationAudience.publication_id == publication.id)
    )
    db.add_all(
        PublicationAudience(
            publication_id=publication.id,
            membership_id=membership_id,
            campaign_id=publication.campaign_id,
        )
        for membership_id in membership_ids
    )


def _audit(
    db: Session,
    access: CampaignAccess,
    actor: uuid.UUID,
    action: str,
    publication: Publication,
    request_id: str | None,
) -> None:
    audit.record(
        db,
        action,
        actor_account_id=actor,
        request_id=request_id,
        workspace_id=access.campaign.workspace_id,
        campaign_id=access.campaign.id,
        target_type="publication",
        target_id=publication.id,
        # Structure only: never titles, snapshot text or member names.
        details={
            "revision": publication.revision,
            "status": publication.status,
            "audience": publication.audience,
            "source_revision": publication.source_revision,
        },
    )


def preview(
    db: Session, access: CampaignAccess, source_id: uuid.UUID, spec: PublishSpec
) -> tuple[int, HandoutContent]:
    """(source revision, exact player content) that ``publish`` would store. Persists nothing."""
    authorize(access, CampaignAction.MANAGE_PUBLICATIONS)
    entry = _previewed_source(db, access, source_id, spec)
    _audience_members(db, access, spec.audience, spec.membership_ids)
    _check_asset(db, access, spec.asset_id)
    return entry.revision, content_of(snapshot_of(entry, spec.fields), spec.asset_id)


def publish(
    db: Session,
    access: CampaignAccess,
    actor: uuid.UUID,
    source_id: uuid.UUID,
    spec: PublishSpec,
    *,
    request_id: str | None,
) -> GmPublicationItem:
    authorize(access, CampaignAction.MANAGE_PUBLICATIONS)
    entry = _previewed_source(db, access, source_id, spec)
    members = _audience_members(db, access, spec.audience, spec.membership_ids)
    _check_asset(db, access, spec.asset_id)
    snapshot = snapshot_of(entry, spec.fields)
    publication = Publication(
        campaign_id=access.campaign.id,
        source_type="lore_entry",
        source_id=entry.id,
        source_revision=entry.revision,
        snapshot=snapshot,
        search_text=search_text_of(snapshot),
        asset_id=spec.asset_id,
        audience=spec.audience,
        status="published",
        revision=1,
        published_by=actor,
        published_at=datetime.now(UTC),
    )
    db.add(publication)
    db.flush()
    _replace_audience(db, publication, members)
    db.flush()
    _audit(db, access, actor, "publication.published", publication, request_id)
    return GmPublicationItem(publication, members, entry.title, stale=False)


def _locked_publication(
    db: Session, access: CampaignAccess, publication_id: uuid.UUID, expected_revision: int
) -> Publication:
    publication = db.scalars(
        select(Publication)
        .where(Publication.id == publication_id, Publication.campaign_id == access.campaign.id)
        .with_for_update()
    ).one_or_none()
    if publication is None:
        raise NOT_FOUND
    if publication.revision != expected_revision:
        raise revision_conflict()
    return publication


def republish(
    db: Session,
    access: CampaignAccess,
    actor: uuid.UUID,
    publication_id: uuid.UUID,
    expected_revision: int,
    spec: PublishSpec,
    *,
    request_id: str | None,
) -> GmPublicationItem:
    """Replaces the snapshot with the *current* source and the given fields/audience."""
    authorize(access, CampaignAction.MANAGE_PUBLICATIONS)
    # Lock order everywhere: memberships, then publications (as revocation does).
    members = _audience_members(db, access, spec.audience, spec.membership_ids)
    publication = _locked_publication(db, access, publication_id, expected_revision)
    entry = _previewed_source(db, access, publication.source_id, spec)
    _check_asset(db, access, spec.asset_id)
    snapshot = snapshot_of(entry, spec.fields)
    publication.snapshot = snapshot
    publication.search_text = search_text_of(snapshot)
    publication.source_revision = entry.revision
    publication.asset_id = spec.asset_id
    publication.audience = spec.audience
    publication.status = "published"
    publication.revision += 1
    publication.published_by = actor
    publication.published_at = datetime.now(UTC)
    _replace_audience(db, publication, members)
    db.flush()
    _audit(db, access, actor, "publication.republished", publication, request_id)
    return GmPublicationItem(publication, members, entry.title, stale=False)


def change_audience(
    db: Session,
    access: CampaignAccess,
    actor: uuid.UUID,
    publication_id: uuid.UUID,
    expected_revision: int,
    audience: Audience,
    membership_ids: tuple[uuid.UUID, ...],
    *,
    request_id: str | None,
) -> GmPublicationItem:
    """Changes who can see the publication; the snapshot itself is untouched."""
    authorize(access, CampaignAction.MANAGE_PUBLICATIONS)
    members = _audience_members(db, access, audience, membership_ids)  # lock order: see above
    publication = _locked_publication(db, access, publication_id, expected_revision)
    publication.audience = audience
    publication.revision += 1
    _replace_audience(db, publication, members)
    db.flush()
    _audit(db, access, actor, "publication.audience_changed", publication, request_id)
    return get_publication(db, access, publication.id)


def unpublish(
    db: Session,
    access: CampaignAccess,
    actor: uuid.UUID,
    publication_id: uuid.UUID,
    expected_revision: int,
    *,
    request_id: str | None,
) -> GmPublicationItem:
    """Removes the publication from every player read path. Idempotent."""
    authorize(access, CampaignAction.MANAGE_PUBLICATIONS)
    publication = db.scalars(
        select(Publication)
        .where(Publication.id == publication_id, Publication.campaign_id == access.campaign.id)
        .with_for_update()
    ).one_or_none()
    if publication is None:
        raise NOT_FOUND
    if publication.status != "unpublished":
        if publication.revision != expected_revision:
            raise revision_conflict()
        publication.status = "unpublished"
        publication.revision += 1
        db.flush()
        _audit(db, access, actor, "publication.unpublished", publication, request_id)
    return get_publication(db, access, publication.id)


def _items(db: Session, publications: list[Publication]) -> list[GmPublicationItem]:
    ids = [p.id for p in publications]
    audiences: dict[uuid.UUID, list[uuid.UUID]] = {i: [] for i in ids}
    for publication_id, membership_id in db.execute(
        select(PublicationAudience.publication_id, PublicationAudience.membership_id)
        .where(PublicationAudience.publication_id.in_(ids))
        .order_by(PublicationAudience.membership_id)
    ):
        audiences[publication_id].append(membership_id)
    sources = {
        row.id: (row.title, row.revision)
        for row in db.execute(
            select(LoreEntry.id, LoreEntry.title, LoreEntry.revision).where(
                LoreEntry.id.in_({p.source_id for p in publications})
            )
        )
    }
    return [
        GmPublicationItem(
            p,
            audiences[p.id],
            sources[p.source_id][0],
            stale=sources[p.source_id][1] > p.source_revision,
        )
        for p in publications
    ]


def list_publications(db: Session, access: CampaignAccess) -> list[GmPublicationItem]:
    authorize(access, CampaignAction.MANAGE_PUBLICATIONS)
    publications = list(
        db.scalars(
            select(Publication)
            .where(Publication.campaign_id == access.campaign.id)
            .order_by(Publication.published_at.desc(), Publication.id)
        )
    )
    return _items(db, publications)


def get_publication(
    db: Session, access: CampaignAccess, publication_id: uuid.UUID
) -> GmPublicationItem:
    authorize(access, CampaignAction.MANAGE_PUBLICATIONS)
    publication = db.scalars(
        select(Publication).where(
            Publication.id == publication_id, Publication.campaign_id == access.campaign.id
        )
    ).one_or_none()
    if publication is None:
        raise NOT_FOUND
    return _items(db, [publication])[0]


def remove_member_from_audiences(
    db: Session,
    access: CampaignAccess,
    actor: uuid.UUID,
    membership_id: uuid.UUID,
    *,
    request_id: str | None,
) -> None:
    """On revocation: targeted publications stop listing the member (not restored on
    reinstatement, like character assignments). Each change bumps the revision."""
    affected = db.scalars(
        select(Publication)
        .join(PublicationAudience, PublicationAudience.publication_id == Publication.id)
        .where(
            PublicationAudience.membership_id == membership_id,
            Publication.campaign_id == access.campaign.id,
        )
        .order_by(Publication.id)  # deterministic lock order: concurrent revocations
        .with_for_update(of=Publication)
    ).all()
    db.execute(
        delete(PublicationAudience).where(
            PublicationAudience.membership_id == membership_id,
            PublicationAudience.campaign_id == access.campaign.id,
        )
    )
    for publication in affected:
        publication.revision += 1
        _audit(db, access, actor, "publication.audience_changed", publication, request_id)
    db.flush()
