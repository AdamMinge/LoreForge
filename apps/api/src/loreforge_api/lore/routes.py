"""GM-only lore authoring endpoints. Every field here is GM-private; players get 403."""

import uuid
from datetime import datetime

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field, model_validator

from loreforge_api.campaigns.routes import Access
from loreforge_api.lore import service
from loreforge_api.lore.models import LoreEntry, LoreRelation
from loreforge_api.schemas import StrictRequest
from loreforge_api.security import CurrentActor, DbSession, request_id

router = APIRouter(tags=["lore"])

MAX_SUMMARY = 20_000
MAX_TEXT = 100_000


class CreateLoreEntryRequest(StrictRequest):
    title: str = Field(min_length=1, max_length=200)
    summary: str = Field(default="", max_length=MAX_SUMMARY)
    body: str = Field(default="", max_length=MAX_TEXT)
    gm_secret: str = Field(default="", max_length=MAX_TEXT)


class UpdateLoreEntryRequest(StrictRequest):
    expected_revision: int = Field(ge=1)
    title: str | None = Field(default=None, min_length=1, max_length=200)
    summary: str | None = Field(default=None, max_length=MAX_SUMMARY)
    body: str | None = Field(default=None, max_length=MAX_TEXT)
    gm_secret: str | None = Field(default=None, max_length=MAX_TEXT)

    @model_validator(mode="after")
    def _has_change(self) -> UpdateLoreEntryRequest:
        if not self.changes():
            raise ValueError("at least one field must change")
        return self

    def changes(self) -> dict[str, str]:
        values = {f: getattr(self, f) for f in service.EDITABLE_FIELDS}
        return {f: v for f, v in values.items() if v is not None}


class GmLoreEntryView(BaseModel):
    id: uuid.UUID
    title: str
    summary: str
    body: str
    gm_secret: str
    revision: int
    updated_at: datetime


class CreateRelationRequest(StrictRequest):
    from_entry_id: uuid.UUID
    to_entry_id: uuid.UUID
    label: str = Field(min_length=1, max_length=100)
    player_visible: bool = False


class GmRelationView(BaseModel):
    id: uuid.UUID
    from_entry_id: uuid.UUID
    to_entry_id: uuid.UUID
    label: str
    player_visible: bool


def _entry_view(entry: LoreEntry) -> GmLoreEntryView:
    return GmLoreEntryView(
        id=entry.id,
        title=entry.title,
        summary=entry.summary,
        body=entry.body,
        gm_secret=entry.gm_secret,
        revision=entry.revision,
        updated_at=entry.updated_at,
    )


def _relation_view(relation: LoreRelation) -> GmRelationView:
    return GmRelationView(
        id=relation.id,
        from_entry_id=relation.from_entry_id,
        to_entry_id=relation.to_entry_id,
        label=relation.label,
        player_visible=relation.player_visible,
    )


# Relation routes come first so "/lore/relations" never parses as an entry ID.


@router.get("/campaigns/{campaign_id}/lore/relations")
def list_relations(access: Access, db: DbSession) -> list[GmRelationView]:
    return [_relation_view(r) for r in service.list_relations(db, access)]


@router.post("/campaigns/{campaign_id}/lore/relations", status_code=201)
def create_relation(
    body: CreateRelationRequest,
    request: Request,
    access: Access,
    actor: CurrentActor,
    db: DbSession,
) -> GmRelationView:
    relation = service.create_relation(
        db,
        access,
        actor.account_id,
        from_entry_id=body.from_entry_id,
        to_entry_id=body.to_entry_id,
        label=body.label,
        player_visible=body.player_visible,
        request_id=request_id(request),
    )
    db.commit()
    return _relation_view(relation)


@router.get("/campaigns/{campaign_id}/lore")
def list_entries(access: Access, db: DbSession) -> list[GmLoreEntryView]:
    return [_entry_view(e) for e in service.list_entries(db, access)]


@router.post("/campaigns/{campaign_id}/lore", status_code=201)
def create_entry(
    body: CreateLoreEntryRequest,
    request: Request,
    access: Access,
    actor: CurrentActor,
    db: DbSession,
) -> GmLoreEntryView:
    entry = service.create_entry(
        db, access, actor.account_id, body.model_dump(), request_id=request_id(request)
    )
    db.commit()
    db.refresh(entry)  # server-side updated_at
    return _entry_view(entry)


@router.get("/campaigns/{campaign_id}/lore/{entry_id}")
def get_entry(entry_id: uuid.UUID, access: Access, db: DbSession) -> GmLoreEntryView:
    return _entry_view(service.get_entry(db, access, entry_id))


@router.patch("/campaigns/{campaign_id}/lore/{entry_id}")
def update_entry(
    entry_id: uuid.UUID,
    body: UpdateLoreEntryRequest,
    request: Request,
    access: Access,
    actor: CurrentActor,
    db: DbSession,
) -> GmLoreEntryView:
    entry = service.update_entry(
        db,
        access,
        actor.account_id,
        entry_id,
        body.expected_revision,
        body.changes(),
        request_id=request_id(request),
    )
    db.commit()
    db.refresh(entry)
    return _entry_view(entry)
