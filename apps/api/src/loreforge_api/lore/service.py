"""GM-private lore authoring (Phase 0 spike). Callers own the transaction."""

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from loreforge_api import audit
from loreforge_api.campaigns.policy import NOT_FOUND, CampaignAccess, CampaignAction, authorize
from loreforge_api.errors import ApiError
from loreforge_api.lore.models import LoreEntry, LoreEntryRevision, LoreRelation

EDITABLE_FIELDS = ("title", "summary", "body", "gm_secret")


def revision_conflict() -> ApiError:
    return ApiError(
        409, "revision_conflict", "This item was changed by someone else. Reload and try again."
    )


def _audit(
    db: Session,
    access: CampaignAccess,
    actor: uuid.UUID,
    action: str,
    target_type: str,
    target_id: uuid.UUID,
    request_id: str | None,
    details: dict[str, Any] | None = None,
) -> None:
    audit.record(
        db,
        action,
        actor_account_id=actor,
        request_id=request_id,
        workspace_id=access.campaign.workspace_id,
        campaign_id=access.campaign.id,
        target_type=target_type,
        target_id=target_id,
        details=details,
    )


def _record_revision(
    db: Session,
    entry: LoreEntry,
    kind: str,
    actor: uuid.UUID,
    operation: uuid.UUID | None,
    restored_from: int | None = None,
) -> None:
    """Appends the full state of ``entry`` at its current revision (same transaction)."""
    db.add(
        LoreEntryRevision(
            campaign_id=entry.campaign_id,
            entry_id=entry.id,
            revision=entry.revision,
            kind=kind,
            title=entry.title,
            summary=entry.summary,
            body=entry.body,
            gm_secret=entry.gm_secret,
            restored_from=restored_from,
            operation_id=operation,
            actor_account_id=actor,
        )
    )


def create_entry(
    db: Session,
    access: CampaignAccess,
    actor: uuid.UUID,
    values: dict[str, str],
    *,
    operation: uuid.UUID | None,
    request_id: str | None,
) -> LoreEntry:
    authorize(access, CampaignAction.MANAGE_LORE)
    entry = LoreEntry(campaign_id=access.campaign.id, revision=1, **values)
    db.add(entry)
    db.flush()
    _record_revision(db, entry, "create", actor, operation)
    _audit(db, access, actor, "lore_entry.created", "lore_entry", entry.id, request_id)
    db.flush()
    return entry


def list_entries(db: Session, access: CampaignAccess) -> list[LoreEntry]:
    authorize(access, CampaignAction.MANAGE_LORE)
    return list(
        db.scalars(
            select(LoreEntry)
            .where(LoreEntry.campaign_id == access.campaign.id)
            .order_by(LoreEntry.created_at, LoreEntry.id)
        )
    )


def get_entry(
    db: Session, access: CampaignAccess, entry_id: uuid.UUID, *, lock: bool = False
) -> LoreEntry:
    """A lore entry of *this* campaign (404 otherwise). ``lock`` takes a row lock."""
    authorize(access, CampaignAction.MANAGE_LORE)
    query = select(LoreEntry).where(
        LoreEntry.id == entry_id, LoreEntry.campaign_id == access.campaign.id
    )
    entry = db.scalars(query.with_for_update(key_share=True) if lock else query).one_or_none()
    if entry is None:
        raise NOT_FOUND
    return entry


def update_entry(
    db: Session,
    access: CampaignAccess,
    actor: uuid.UUID,
    entry_id: uuid.UUID,
    expected_revision: int,
    changes: dict[str, str],
    *,
    operation: uuid.UUID | None,
    request_id: str | None,
) -> LoreEntry:
    entry = get_entry(db, access, entry_id, lock=True)
    if entry.revision != expected_revision:
        raise revision_conflict()
    for field, value in changes.items():
        setattr(entry, field, value)
    entry.revision += 1
    db.flush()
    _record_revision(db, entry, "update", actor, operation)
    _audit(
        db,
        access,
        actor,
        "lore_entry.updated",
        "lore_entry",
        entry.id,
        request_id,
        {"fields": sorted(changes), "revision": entry.revision},  # names only, never content
    )
    return entry


def list_revisions(
    db: Session, access: CampaignAccess, entry_id: uuid.UUID
) -> list[LoreEntryRevision]:
    entry = get_entry(db, access, entry_id)
    return list(
        db.scalars(
            select(LoreEntryRevision)
            .where(LoreEntryRevision.entry_id == entry.id)
            .order_by(LoreEntryRevision.revision)
        )
    )


def get_revision(
    db: Session, access: CampaignAccess, entry_id: uuid.UUID, revision: int
) -> LoreEntryRevision:
    entry = get_entry(db, access, entry_id)
    found = db.scalars(
        select(LoreEntryRevision).where(
            LoreEntryRevision.entry_id == entry.id, LoreEntryRevision.revision == revision
        )
    ).one_or_none()
    if found is None:
        raise NOT_FOUND
    return found


def restore_entry(
    db: Session,
    access: CampaignAccess,
    actor: uuid.UUID,
    entry_id: uuid.UUID,
    expected_revision: int,
    to_revision: int,
    *,
    operation: uuid.UUID | None,
    request_id: str | None,
) -> LoreEntry:
    """Compensation, not rewriting history: a *new* revision equal to an earlier one."""
    entry = get_entry(db, access, entry_id, lock=True)
    if entry.revision != expected_revision:
        raise revision_conflict()
    source = get_revision(db, access, entry_id, to_revision)
    if all(getattr(entry, f) == getattr(source, f) for f in EDITABLE_FIELDS):
        # Would bump the revision (and stale every publication) without changing anything.
        raise ApiError(
            422, "nothing_to_restore", "That revision has the same content as the current one."
        )
    for field in EDITABLE_FIELDS:
        setattr(entry, field, getattr(source, field))
    entry.revision += 1
    db.flush()
    _record_revision(db, entry, "restore", actor, operation, restored_from=to_revision)
    _audit(
        db,
        access,
        actor,
        "lore_entry.restored",
        "lore_entry",
        entry.id,
        request_id,
        {"revision": entry.revision, "restored_from": to_revision},
    )
    db.flush()
    return entry


def get_relation(db: Session, access: CampaignAccess, relation_id: uuid.UUID) -> LoreRelation:
    authorize(access, CampaignAction.MANAGE_LORE)
    relation = db.scalars(
        select(LoreRelation).where(
            LoreRelation.id == relation_id, LoreRelation.campaign_id == access.campaign.id
        )
    ).one_or_none()
    if relation is None:
        raise NOT_FOUND
    return relation


def create_relation(
    db: Session,
    access: CampaignAccess,
    actor: uuid.UUID,
    *,
    from_entry_id: uuid.UUID,
    to_entry_id: uuid.UUID,
    label: str,
    player_visible: bool,
    request_id: str | None,
) -> LoreRelation:
    authorize(access, CampaignAction.MANAGE_LORE)
    if from_entry_id == to_entry_id:
        raise ApiError(422, "validation_error", "A relation must link two different entries.")
    for entry_id in (from_entry_id, to_entry_id):
        get_entry(db, access, entry_id)  # 404 for an entry outside this campaign
    relation = LoreRelation(
        campaign_id=access.campaign.id,
        from_entry_id=from_entry_id,
        to_entry_id=to_entry_id,
        label=label,
        player_visible=player_visible,
    )
    db.add(relation)
    db.flush()
    _audit(db, access, actor, "lore_relation.created", "lore_relation", relation.id, request_id)
    return relation


def list_relations(db: Session, access: CampaignAccess) -> list[LoreRelation]:
    authorize(access, CampaignAction.MANAGE_LORE)
    return list(
        db.scalars(
            select(LoreRelation)
            .where(LoreRelation.campaign_id == access.campaign.id)
            .order_by(LoreRelation.created_at, LoreRelation.id)
        )
    )


def _changeset_error(
    status: int, code: str, message: str, index: int, field: str, field_message: str
) -> ApiError:
    """Identifies the failing operation by index only (no titles or content)."""
    return ApiError(
        status,
        code,
        message,
        fields=[
            {"loc": ["body", "operations", index, field], "type": code, "message": field_message}
        ],
    )


def apply_changeset(
    db: Session,
    access: CampaignAccess,
    actor: uuid.UUID,
    operations: list[tuple[uuid.UUID, int, dict[str, str]]],
    *,
    operation: uuid.UUID | None,
    request_id: str | None,
) -> list[LoreEntry]:
    """All-or-nothing: validates every target and revision under row locks, then applies.

    Locks are taken in entry-ID order whatever the request order, so overlapping change
    sets cannot deadlock. Any failure raises before (or rolls back) every change.
    """
    authorize(access, CampaignAction.MANAGE_LORE)
    seen: set[uuid.UUID] = set()
    for index, (entry_id, _, _) in enumerate(operations):
        if entry_id in seen:
            raise _changeset_error(
                422,
                "changeset_invalid",
                "The change set is invalid.",
                index,
                "entry_id",
                "Each entry may appear only once.",
            )
        seen.add(entry_id)
    locked = {
        e.id: e
        for e in db.scalars(
            select(LoreEntry)
            .where(LoreEntry.id.in_(seen), LoreEntry.campaign_id == access.campaign.id)
            .order_by(LoreEntry.id)
            .with_for_update(key_share=True)  # FOR NO KEY UPDATE: keys never change
        )
    }
    for index, (entry_id, expected, _) in enumerate(operations):
        entry = locked.get(entry_id)
        if entry is None:  # unknown or another campaign's: same answer
            raise _changeset_error(
                422,
                "changeset_invalid",
                "The change set is invalid.",
                index,
                "entry_id",
                "Unknown entry.",
            )
        if entry.revision != expected:
            raise _changeset_error(
                409,
                "revision_conflict",
                "Part of this change set was changed by someone else. Nothing was saved.",
                index,
                "expected_revision",
                "This entry changed since it was read.",
            )
    return [
        update_entry(
            db,
            access,
            actor,
            entry_id,
            expected,
            changes,
            operation=operation,
            request_id=request_id,
        )
        for entry_id, expected, changes in operations
    ]
