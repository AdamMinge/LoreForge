"""GM publication management endpoints (preview, publish, republish, audience, unpublish).

Player read paths live separately (``/handouts`` and ``/feed``) and only ever build
``HandoutView`` from snapshots.
"""

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from loreforge_api.campaigns.routes import Access
from loreforge_api.publication import service
from loreforge_api.publication.service import Audience, PublishableField
from loreforge_api.schemas import StrictRequest
from loreforge_api.security import CurrentActor, DbSession, request_id

router = APIRouter(tags=["publications"])


class HandoutContentView(BaseModel):
    """Exactly the content a player receives for a publication (and what preview shows)."""

    title: str
    summary: str | None
    body: str | None
    has_asset: bool


class PreviewView(BaseModel):
    source_revision: int = Field(description="Send back as expected_source_revision.")
    player_view: HandoutContentView


class _PublishSettings(StrictRequest):
    expected_source_revision: int = Field(
        ge=1, description="Source revision shown in the preview; 409 source_changed if stale."
    )
    fields: list[PublishableField] = Field(
        default_factory=list,
        max_length=2,
        description=(
            "Opt-in fields besides the always-published title. GM secrets are never publishable."
        ),
    )
    audience: Audience
    membership_ids: list[uuid.UUID] = Field(default_factory=list, max_length=service.MAX_AUDIENCE)
    asset_id: uuid.UUID | None = None

    def spec(self) -> service.PublishSpec:
        return service.PublishSpec(
            expected_source_revision=self.expected_source_revision,
            fields=frozenset(self.fields),
            audience=self.audience,
            membership_ids=tuple(self.membership_ids),
            asset_id=self.asset_id,
        )


class PublishRequest(_PublishSettings):
    source_id: uuid.UUID


class RepublishRequest(_PublishSettings):
    expected_revision: int = Field(ge=1)


class ChangeAudienceRequest(StrictRequest):
    expected_revision: int = Field(ge=1)
    audience: Audience
    membership_ids: list[uuid.UUID] = Field(default_factory=list, max_length=service.MAX_AUDIENCE)


class UnpublishRequest(StrictRequest):
    expected_revision: int = Field(ge=1)


class GmPublicationView(BaseModel):
    id: uuid.UUID
    source_id: uuid.UUID
    source_title: str = Field(description="Current GM title of the source (GM-only).")
    source_revision: int
    stale: bool = Field(description="The source changed after this snapshot was taken.")
    status: Literal["published", "unpublished"]
    audience: Audience
    membership_ids: list[uuid.UUID]
    fields: list[PublishableField]
    asset_id: uuid.UUID | None
    revision: int
    published_at: datetime
    player_view: HandoutContentView


def content_view(content: service.HandoutContent) -> HandoutContentView:
    return HandoutContentView(
        title=content.title,
        summary=content.summary,
        body=content.body,
        has_asset=content.has_asset,
    )


def _view(item: service.GmPublicationItem) -> GmPublicationView:
    p = item.publication
    return GmPublicationView(
        id=p.id,
        source_id=p.source_id,
        source_title=item.source_title,
        source_revision=p.source_revision,
        stale=item.stale,
        status="unpublished" if p.status == "unpublished" else "published",
        audience="selected" if p.audience == "selected" else "all_players",
        membership_ids=item.membership_ids,
        fields=item.fields,
        asset_id=p.asset_id,
        revision=p.revision,
        published_at=p.published_at,
        player_view=content_view(item.content),
    )


@router.get("/campaigns/{campaign_id}/publications")
def list_publications(access: Access, db: DbSession) -> list[GmPublicationView]:
    return [_view(i) for i in service.list_publications(db, access)]


@router.post("/campaigns/{campaign_id}/publications/preview")
def preview_publication(body: PublishRequest, access: Access, db: DbSession) -> PreviewView:
    source_revision, content = service.preview(db, access, body.source_id, body.spec())
    return PreviewView(source_revision=source_revision, player_view=content_view(content))


@router.post("/campaigns/{campaign_id}/publications", status_code=201)
def publish(
    body: PublishRequest,
    request: Request,
    access: Access,
    actor: CurrentActor,
    db: DbSession,
) -> GmPublicationView:
    item = service.publish(
        db, access, actor.account_id, body.source_id, body.spec(), request_id=request_id(request)
    )
    db.commit()
    return _view(item)


@router.get("/campaigns/{campaign_id}/publications/{publication_id}")
def get_publication(publication_id: uuid.UUID, access: Access, db: DbSession) -> GmPublicationView:
    return _view(service.get_publication(db, access, publication_id))


@router.post("/campaigns/{campaign_id}/publications/{publication_id}/republish")
def republish(
    publication_id: uuid.UUID,
    body: RepublishRequest,
    request: Request,
    access: Access,
    actor: CurrentActor,
    db: DbSession,
) -> GmPublicationView:
    item = service.republish(
        db,
        access,
        actor.account_id,
        publication_id,
        body.expected_revision,
        body.spec(),
        request_id=request_id(request),
    )
    db.commit()
    return _view(item)


@router.post("/campaigns/{campaign_id}/publications/{publication_id}/audience")
def change_audience(
    publication_id: uuid.UUID,
    body: ChangeAudienceRequest,
    request: Request,
    access: Access,
    actor: CurrentActor,
    db: DbSession,
) -> GmPublicationView:
    item = service.change_audience(
        db,
        access,
        actor.account_id,
        publication_id,
        body.expected_revision,
        body.audience,
        tuple(body.membership_ids),
        request_id=request_id(request),
    )
    db.commit()
    return _view(item)


@router.post("/campaigns/{campaign_id}/publications/{publication_id}/unpublish")
def unpublish(
    publication_id: uuid.UUID,
    body: UnpublishRequest,
    request: Request,
    access: Access,
    actor: CurrentActor,
    db: DbSession,
) -> GmPublicationView:
    item = service.unpublish(
        db,
        access,
        actor.account_id,
        publication_id,
        body.expected_revision,
        request_id=request_id(request),
    )
    db.commit()
    return _view(item)
