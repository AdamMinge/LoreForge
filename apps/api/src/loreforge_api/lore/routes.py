"""GM-only lore authoring endpoints. Every field here is GM-private; players get 403."""

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field, model_validator

from loreforge_api.campaigns.routes import Access
from loreforge_api.errors import ApiError
from loreforge_api.lore import service
from loreforge_api.lore.models import LoreEntry, LoreEntryRevision, LoreRelation
from loreforge_api.operations.http import OperationKey, campaign_scope, digest_of, mark_replayed
from loreforge_api.operations.service import Claim, claim, complete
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
#
# Every mutation is an idempotent operation: claim the key in the transaction; a replay
# re-authorizes (the Access dependency) and re-projects the *current* target.


@router.get("/campaigns/{campaign_id}/lore/relations")
def list_relations(access: Access, db: DbSession) -> list[GmRelationView]:
    return [_relation_view(r) for r in service.list_relations(db, access)]


@router.post("/campaigns/{campaign_id}/lore/relations", status_code=201)
def create_relation(
    body: CreateRelationRequest,
    request: Request,
    response: Response,
    access: Access,
    actor: CurrentActor,
    db: DbSession,
    key: OperationKey,
) -> GmRelationView:
    claimed = claim(db, actor.account_id, campaign_scope(access), key, digest_of(request, body))
    if not claimed.is_new:
        mark_replayed(response, claimed.record)
        return _relation_view(service.get_relation(db, access, _result(claimed)))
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
    complete(db, claimed, result_type="lore_relation", result_id=relation.id, http_status=201)
    db.commit()
    return _relation_view(relation)


@router.get("/campaigns/{campaign_id}/lore")
def list_entries(access: Access, db: DbSession) -> list[GmLoreEntryView]:
    return [_entry_view(e) for e in service.list_entries(db, access)]


def _result(claimed: Claim) -> uuid.UUID:
    if claimed.record.result_id is None:  # pragma: no cover - always set on completion
        raise ApiError(500, "internal_error", "The operation has no recorded result.")
    return claimed.record.result_id


def _replay_entry(
    db: DbSession, access: Access, response: Response, claimed: Claim
) -> GmLoreEntryView:
    mark_replayed(response, claimed.record)
    return _entry_view(service.get_entry(db, access, _result(claimed)))


@router.post("/campaigns/{campaign_id}/lore", status_code=201)
def create_entry(
    body: CreateLoreEntryRequest,
    request: Request,
    response: Response,
    access: Access,
    actor: CurrentActor,
    db: DbSession,
    key: OperationKey,
) -> GmLoreEntryView:
    claimed = claim(db, actor.account_id, campaign_scope(access), key, digest_of(request, body))
    if not claimed.is_new:
        return _replay_entry(db, access, response, claimed)
    entry = service.create_entry(
        db,
        access,
        actor.account_id,
        body.model_dump(),
        operation=claimed.record.id,
        request_id=request_id(request),
    )
    complete(db, claimed, result_type="lore_entry", result_id=entry.id, http_status=201)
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
    response: Response,
    access: Access,
    actor: CurrentActor,
    db: DbSession,
    key: OperationKey,
) -> GmLoreEntryView:
    claimed = claim(db, actor.account_id, campaign_scope(access), key, digest_of(request, body))
    if not claimed.is_new:
        return _replay_entry(db, access, response, claimed)
    entry = service.update_entry(
        db,
        access,
        actor.account_id,
        entry_id,
        body.expected_revision,
        body.changes(),
        operation=claimed.record.id,
        request_id=request_id(request),
    )
    complete(db, claimed, result_type="lore_entry", result_id=entry.id, http_status=200)
    db.commit()
    db.refresh(entry)
    return _entry_view(entry)


class RestoreRequest(StrictRequest):
    expected_revision: int = Field(ge=1)
    to_revision: int = Field(ge=1)


class GmLoreRevisionView(BaseModel):
    revision: int
    kind: Literal["baseline", "create", "update", "restore"]
    restored_from: int | None
    recorded_at: datetime
    actor_account_id: uuid.UUID | None


class GmLoreRevisionContent(GmLoreRevisionView):
    title: str
    summary: str
    body: str
    gm_secret: str


def _revision_view(r: LoreEntryRevision) -> GmLoreRevisionView:
    return GmLoreRevisionView(
        revision=r.revision,
        kind=r.kind,  # guarded by the CHECK constraint
        restored_from=r.restored_from,
        recorded_at=r.recorded_at,
        actor_account_id=r.actor_account_id,
    )


@router.get("/campaigns/{campaign_id}/lore/{entry_id}/revisions")
def list_revisions(entry_id: uuid.UUID, access: Access, db: DbSession) -> list[GmLoreRevisionView]:
    return [_revision_view(r) for r in service.list_revisions(db, access, entry_id)]


@router.get("/campaigns/{campaign_id}/lore/{entry_id}/revisions/{revision}")
def get_revision(
    entry_id: uuid.UUID, revision: int, access: Access, db: DbSession
) -> GmLoreRevisionContent:
    """As-of reconstruction: the full entry exactly as it was at ``revision``."""
    r = service.get_revision(db, access, entry_id, revision)
    return GmLoreRevisionContent(
        **_revision_view(r).model_dump(),
        title=r.title,
        summary=r.summary,
        body=r.body,
        gm_secret=r.gm_secret,
    )


@router.post("/campaigns/{campaign_id}/lore/{entry_id}/restore")
def restore_entry(
    entry_id: uuid.UUID,
    body: RestoreRequest,
    request: Request,
    response: Response,
    access: Access,
    actor: CurrentActor,
    db: DbSession,
    key: OperationKey,
) -> GmLoreEntryView:
    """Compensating operation: a new revision equal to ``to_revision``; history is kept."""
    claimed = claim(db, actor.account_id, campaign_scope(access), key, digest_of(request, body))
    if not claimed.is_new:
        return _replay_entry(db, access, response, claimed)
    entry = service.restore_entry(
        db,
        access,
        actor.account_id,
        entry_id,
        body.expected_revision,
        body.to_revision,
        operation=claimed.record.id,
        request_id=request_id(request),
    )
    complete(db, claimed, result_type="lore_entry", result_id=entry.id, http_status=200)
    db.commit()
    db.refresh(entry)
    return _entry_view(entry)


class ChangeSetOperation(UpdateLoreEntryRequest):
    entry_id: uuid.UUID


class ChangeSetRequest(StrictRequest):
    operations: list[ChangeSetOperation] = Field(min_length=1, max_length=50)


class ChangeSetResult(BaseModel):
    entries: list[GmLoreEntryView]


@router.post("/campaigns/{campaign_id}/lore/changesets")
def apply_changeset(
    body: ChangeSetRequest,
    request: Request,
    response: Response,
    access: Access,
    actor: CurrentActor,
    db: DbSession,
    key: OperationKey,
) -> ChangeSetResult:
    """Several entry updates committed atomically (all or nothing)."""
    claimed = claim(db, actor.account_id, campaign_scope(access), key, digest_of(request, body))
    if not claimed.is_new:
        # Same digest, so the same body: re-project its entries under current access.
        mark_replayed(response, claimed.record)
        return ChangeSetResult(
            entries=[
                _entry_view(service.get_entry(db, access, o.entry_id)) for o in body.operations
            ]
        )
    updated = service.apply_changeset(
        db,
        access,
        actor.account_id,
        [(o.entry_id, o.expected_revision, o.changes()) for o in body.operations],
        operation=claimed.record.id,
        request_id=request_id(request),
    )
    complete(db, claimed, result_type="lore_changeset", result_id=None, http_status=200)
    db.commit()
    for entry in updated:
        db.refresh(entry)
    return ChangeSetResult(entries=[_entry_view(e) for e in updated])
