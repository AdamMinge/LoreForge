"""Player read paths: feed (polled, conditional), handout, search, related links.

Handlers here can only return ``HandoutView``/``RelatedHandoutView`` built from
publication snapshots. The GM may call them too and sees every published item.
"""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, Field

from loreforge_api.assets.routes import image_response, store_of
from loreforge_api.campaigns.routes import Access
from loreforge_api.publication import reads
from loreforge_api.security import DbSession

router = APIRouter(tags=["handouts"])


class HandoutView(BaseModel):
    id: uuid.UUID = Field(description="Publication ID (never the private source ID).")
    title: str
    summary: str | None
    body: str | None
    has_asset: bool
    # No revision: it would also count GM-private audience changes (co-recipient leak).
    published_at: datetime = Field(description="Changes only when the GM (re)publishes.")


class FeedView(BaseModel):
    handouts: list[HandoutView]


class RelatedHandoutView(BaseModel):
    label: str
    direction: Literal["outgoing", "incoming"]
    handout_id: uuid.UUID
    title: str


def _view(handout: reads.Handout) -> HandoutView:
    c = handout.content
    return HandoutView(
        id=handout.id,
        title=c.title,
        summary=c.summary,
        body=c.body,
        has_asset=c.has_asset,
        published_at=handout.published_at,
    )


def _matches(if_none_match: str | None, etag: str) -> bool:
    if not if_none_match:
        return False
    candidates = {tag.strip().removeprefix("W/") for tag in if_none_match.split(",")}
    return etag in candidates or "*" in candidates


@router.get(
    "/campaigns/{campaign_id}/feed",
    responses={304: {"description": "The caller's authorized view is unchanged."}},
)
def feed(access: Access, db: DbSession, request: Request, response: Response) -> FeedView:
    """Everything published to the caller in this campaign. Poll with ``If-None-Match``.

    The ETag hashes only this response body, so it cannot signal hidden changes.
    """
    view = FeedView(handouts=[_view(h) for h in reads.feed(db, access)])
    etag = reads.etag_of(view.model_dump(mode="json"))
    if _matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers={"ETag": etag})  # type: ignore[return-value]
    response.headers["ETag"] = etag
    return view


@router.get("/campaigns/{campaign_id}/handouts/search")
def search_handouts(
    access: Access,
    db: DbSession,
    q: Annotated[str, Query(min_length=1, max_length=200)],
) -> list[HandoutView]:
    return [_view(h) for h in reads.search(db, access, q)]


@router.get("/campaigns/{campaign_id}/handouts/{publication_id}")
def get_handout(publication_id: uuid.UUID, access: Access, db: DbSession) -> HandoutView:
    return _view(reads.get_handout(db, access, publication_id))


@router.get("/campaigns/{campaign_id}/handouts/{publication_id}/related")
def related_handouts(
    publication_id: uuid.UUID, access: Access, db: DbSession
) -> list[RelatedHandoutView]:
    return [
        RelatedHandoutView(
            label=link.label,
            direction=link.direction,
            handout_id=link.handout_id,
            title=link.title,
        )
        for link in reads.related(db, access, publication_id)
    ]


@router.get(
    "/campaigns/{campaign_id}/handouts/{publication_id}/asset",
    response_class=Response,
    responses={200: {"content": {"image/*": {}}}},
)
def handout_asset(
    publication_id: uuid.UUID, request: Request, access: Access, db: DbSession
) -> Response:
    """The handout's image, only if the handout is published to the caller."""
    return image_response(store_of(request), reads.handout_asset(db, access, publication_id))
