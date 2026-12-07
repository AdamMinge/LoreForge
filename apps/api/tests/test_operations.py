"""P0-04 T1: operation (idempotency) core and append-only revision storage."""

import threading
import uuid

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from loreforge_api.errors import ApiError
from loreforge_api.lore.models import LoreEntry, LoreEntryRevision
from loreforge_api.operations.models import Operation
from loreforge_api.operations.service import claim, complete, request_digest
from tests.world import World

ROUTE = "/api/v1/campaigns/{campaign_id}/lore"


def test_digest_is_canonical_and_covers_every_request_part() -> None:
    cid = uuid.uuid4()
    base = request_digest("POST", ROUTE, {"campaign_id": cid}, {"a": 1, "b": [1, 2]})
    assert len(base) == 32
    assert base == request_digest("POST", ROUTE, {"campaign_id": str(cid)}, {"b": [1, 2], "a": 1})
    for other in (
        request_digest("PATCH", ROUTE, {"campaign_id": cid}, {"a": 1, "b": [1, 2]}),
        request_digest("POST", ROUTE + "/x", {"campaign_id": cid}, {"a": 1, "b": [1, 2]}),
        request_digest("POST", ROUTE, {"campaign_id": uuid.uuid4()}, {"a": 1, "b": [1, 2]}),
        request_digest("POST", ROUTE, {"campaign_id": cid}, {"a": 2, "b": [1, 2]}),
        request_digest("POST", ROUTE, {"campaign_id": cid}, {"a": 1, "b": [2, 1]}),
        request_digest(
            "POST", ROUTE, {"campaign_id": cid}, {"a": 1, "b": [1, 2]}, query=[("x", "1")]
        ),
    ):
        assert other != base
    one = request_digest("POST", ROUTE, {}, None, query=[("x", "1"), ("y", "2")])
    assert one == request_digest("POST", ROUTE, {}, None, query=[("y", "2"), ("x", "1")])
    assert one != request_digest("POST", ROUTE, {}, None, query=[("x", "2"), ("y", "2")])


def test_operation_key_is_unique_per_actor_scope_and_id(db: Session, world: World) -> None:
    key = uuid.uuid4()

    def row(actor: uuid.UUID, scope: str) -> Operation:
        return Operation(
            operation_id=key, actor_account_id=actor, scope=scope, request_digest=b"d" * 32
        )

    db.add_all([row(world.gm, "campaign:a"), row(world.alice, "campaign:a")])
    db.add(row(world.gm, "campaign:b"))
    db.commit()
    db.add(row(world.gm, "campaign:a"))
    with pytest.raises(IntegrityError):
        db.commit()


def test_claim_is_new_then_replays_then_rejects_a_changed_request(
    db: Session, world: World
) -> None:
    key = uuid.uuid4()
    first = claim(db, world.gm, "campaign:a", key, b"1" * 32)
    assert first.is_new
    complete(db, first, result_type="lore_entry", result_id=world.campaign_a, http_status=201)
    db.commit()

    again = claim(db, world.gm, "campaign:a", key, b"1" * 32)
    assert not again.is_new
    assert (again.record.result_type, again.record.http_status) == ("lore_entry", 201)
    with pytest.raises(ApiError) as excinfo:
        claim(db, world.gm, "campaign:a", key, b"2" * 32)
    assert (excinfo.value.status_code, excinfo.value.code) == (409, "operation_id_reused")


def test_a_failed_request_releases_its_key(db: Session, world: World) -> None:
    key = uuid.uuid4()
    assert claim(db, world.gm, "campaign:a", key, b"1" * 32).is_new
    db.rollback()  # the mutation failed: nothing, including the claim, persists
    assert claim(db, world.gm, "campaign:a", key, b"1" * 32).is_new


def test_concurrent_twin_waits_for_the_first_and_then_replays(engine: Engine, world: World) -> None:
    key = uuid.uuid4()
    first_session = Session(engine)
    first = claim(first_session, world.gm, "campaign:a", key, b"1" * 32)
    assert first.is_new
    result: dict[str, bool] = {}

    def twin() -> None:
        with Session(engine) as second:
            result["is_new"] = claim(second, world.gm, "campaign:a", key, b"1" * 32).is_new

    thread = threading.Thread(target=twin)
    thread.start()
    thread.join(timeout=0.5)
    assert thread.is_alive()  # blocked on the unique index while the first is in flight
    complete(first_session, first, result_type="x", result_id=None, http_status=200)
    first_session.commit()
    first_session.close()
    thread.join(timeout=5)
    assert result == {"is_new": False}


def test_lore_revisions_are_append_only(db: Session, world: World) -> None:
    entry = LoreEntry(campaign_id=world.campaign_a, title="T")
    db.add(entry)
    db.flush()
    db.add(
        LoreEntryRevision(
            campaign_id=world.campaign_a,
            entry_id=entry.id,
            revision=1,
            kind="create",
            title="T",
            summary="",
            body="",
            gm_secret="",
            actor_account_id=world.gm,
        )
    )
    db.commit()
    for statement in (
        "UPDATE lore_entry_revision SET title = 'tampered'",
        "DELETE FROM lore_entry_revision",
        "TRUNCATE lore_entry_revision",
    ):
        with pytest.raises(DBAPIError, match="append-only"):
            db.execute(text(statement))
        db.rollback()
    assert db.scalars(select(LoreEntryRevision.title)).all() == ["T"]


def test_revision_must_belong_to_an_entry_of_the_same_campaign(db: Session, world: World) -> None:
    entry = LoreEntry(campaign_id=world.campaign_a, title="T")
    db.add(entry)
    db.flush()
    db.add(
        LoreEntryRevision(
            campaign_id=world.campaign_b,
            entry_id=entry.id,
            revision=1,
            kind="create",
            title="T",
            summary="",
            body="",
            gm_secret="",
            actor_account_id=world.gm,
        )
    )
    with pytest.raises(IntegrityError):
        db.commit()
