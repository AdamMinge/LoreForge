"""P0-04 T2: idempotent lore writes (REL-01/02), revision history and restore (REL-04)."""

import threading
import uuid
from typing import Any

import httpx2
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from loreforge_api.audit import AuditEvent
from loreforge_api.config import Settings
from loreforge_api.lore.models import LoreEntry, LoreEntryRevision
from loreforge_api.main import create_app
from loreforge_api.operations.models import Operation
from tests.helpers import csrf, signed_in
from tests.world import SECRET_MARKER, World

API = "/api/v1"
ORIGINAL = {
    "title": "Old Mill",
    "summary": "A ruined mill",
    "body": "Avoid it",
    "gm_secret": f"{SECRET_MARKER} vampire",
}


def op(key: uuid.UUID | str, token: str) -> dict[str, str]:
    return {**csrf(token), "Operation-Id": str(key)}


def lore_path(world: World, *parts: object) -> str:
    return "/".join([f"{API}/campaigns/{world.campaign_a}/lore", *map(str, parts)])


def count(db: Session, model: Any, *where: Any) -> int:
    db.expire_all()
    return db.scalar(select(func.count()).select_from(model).where(*where)) or 0


def create(app: FastAPI, world: World) -> dict[str, Any]:
    gm, token = signed_in(app, "gm")
    r = gm.post(lore_path(world), json=ORIGINAL, headers=op(uuid.uuid4(), token))
    assert r.status_code == 201, r.text
    entry: dict[str, Any] = r.json()
    return entry


def patch(
    app: FastAPI,
    world: World,
    entry_id: str,
    expected: int,
    key: uuid.UUID | None = None,
    **changes: str,
) -> httpx2.Response:
    gm, token = signed_in(app, "gm")
    return gm.patch(
        lore_path(world, entry_id),
        json={"expected_revision": expected, **changes},
        headers=op(key or uuid.uuid4(), token),
    )


# --- operation IDs ---------------------------------------------------------------------------


def test_duplicate_create_has_exactly_one_effect(app: FastAPI, world: World, db: Session) -> None:
    gm, token = signed_in(app, "gm")
    key = uuid.uuid4()
    first = gm.post(lore_path(world), json=ORIGINAL, headers=op(key, token))
    second = gm.post(lore_path(world), json=ORIGINAL, headers=op(key, token))
    assert (first.status_code, second.status_code) == (201, 201)
    assert first.json()["id"] == second.json()["id"]
    assert "Operation-Replayed" not in first.headers
    assert second.headers["Operation-Replayed"] == "true"
    assert count(db, LoreEntry) == 1
    assert count(db, LoreEntryRevision) == 1
    assert count(db, Operation) == 1
    assert count(db, AuditEvent, AuditEvent.action == "lore_entry.created") == 1
    revision = db.scalars(select(LoreEntryRevision)).one()
    operation = db.scalars(select(Operation)).one()
    assert (revision.operation_id, revision.actor_account_id) == (operation.id, world.gm)
    assert operation.operation_id == key


def test_replay_works_after_a_server_restart(
    app: FastAPI, db_settings: Settings, world: World, db: Session
) -> None:
    gm, token = signed_in(app, "gm")
    key = uuid.uuid4()
    first = gm.post(lore_path(world), json=ORIGINAL, headers=op(key, token))
    restarted = create_app(db_settings)  # fresh process state: limiters, pools, caches
    try:
        client, token2 = signed_in(restarted, "gm")
        again = client.post(lore_path(world), json=ORIGINAL, headers=op(key, token2))
    finally:
        restarted.state.engine.dispose()
    assert (again.status_code, again.json()["id"]) == (201, first.json()["id"])
    assert count(db, LoreEntry) == 1


def test_same_key_with_a_different_request_is_rejected(
    app: FastAPI, world: World, db: Session
) -> None:
    gm, token = signed_in(app, "gm")
    key = uuid.uuid4()
    gm.post(lore_path(world), json=ORIGINAL, headers=op(key, token))
    changed = gm.post(lore_path(world), json={**ORIGINAL, "title": "Other"}, headers=op(key, token))
    assert changed.status_code == 409
    assert changed.json()["error"]["code"] == "operation_id_reused"
    assert SECRET_MARKER not in changed.text
    assert count(db, LoreEntry) == 1


def test_operation_id_is_required_and_must_be_a_uuid(app: FastAPI, world: World) -> None:
    gm, token = signed_in(app, "gm")
    for headers in ({**csrf(token), "Operation-Id": ""}, op("not-a-uuid", token)):
        r = gm.post(lore_path(world), json=ORIGINAL, headers=headers)
        assert r.status_code == 422
        assert r.json()["error"]["code"] == "operation_id_required"
        assert "not-a-uuid" not in r.text


def test_replay_returns_current_state_not_a_stored_response(app: FastAPI, world: World) -> None:
    gm, token = signed_in(app, "gm")
    key = uuid.uuid4()
    created = gm.post(lore_path(world), json=ORIGINAL, headers=op(key, token)).json()
    patch(app, world, created["id"], 1, title="Renamed")
    replay = gm.post(lore_path(world), json=ORIGINAL, headers=op(key, token))
    assert replay.json()["title"] == "Renamed"
    assert replay.json()["revision"] == 2


def test_replayed_update_does_not_apply_twice(app: FastAPI, world: World, db: Session) -> None:
    entry = create(app, world)
    key = uuid.uuid4()
    first = patch(app, world, entry["id"], 1, key, summary="New")
    second = patch(app, world, entry["id"], 1, key, summary="New")
    assert (first.status_code, second.status_code) == (200, 200)
    assert second.headers["Operation-Replayed"] == "true"
    assert second.json()["revision"] == 2
    assert count(db, LoreEntryRevision) == 2


def test_a_failed_request_can_be_retried_with_the_same_key(app: FastAPI, world: World) -> None:
    entry = create(app, world)
    key = uuid.uuid4()
    assert patch(app, world, entry["id"], 1, key, summary="A").status_code == 200
    stale = patch(app, world, entry["id"], 1, uuid.uuid4(), summary="B")
    assert stale.status_code == 409
    retry_key = uuid.uuid4()
    assert patch(app, world, entry["id"], 9, retry_key, summary="C").status_code == 409
    # Nothing of the failed attempt persisted, so the corrected retry may reuse its key.
    assert patch(app, world, entry["id"], 2, retry_key, summary="C").status_code == 200


def test_two_writers_with_the_same_expected_revision(
    app: FastAPI, world: World, db: Session
) -> None:
    entry = create(app, world)
    clients = [signed_in(app, "gm") for _ in range(2)]
    barrier = threading.Barrier(2)
    statuses: list[int] = []

    def write(index: int) -> None:
        client, token = clients[index]
        barrier.wait()
        r = client.patch(
            lore_path(world, entry["id"]),
            json={"expected_revision": 1, "summary": f"writer {index}"},
            headers=op(uuid.uuid4(), token),
        )
        statuses.append(r.status_code)

    threads = [threading.Thread(target=write, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert sorted(statuses) == [200, 409]
    revisions = db.scalars(
        select(LoreEntryRevision.revision).order_by(LoreEntryRevision.revision)
    ).all()
    assert revisions == [1, 2]


# --- history ---------------------------------------------------------------------------------


def test_every_prior_revision_can_be_reconstructed(app: FastAPI, world: World) -> None:
    entry = create(app, world)
    patch(app, world, entry["id"], 1, summary="Second")
    patch(app, world, entry["id"], 2, gm_secret="Third secret")
    gm, _ = signed_in(app, "gm")
    listing = gm.get(lore_path(world, entry["id"], "revisions")).json()
    assert [(r["revision"], r["kind"]) for r in listing] == [
        (1, "create"),
        (2, "update"),
        (3, "update"),
    ]
    first = gm.get(lore_path(world, entry["id"], "revisions", 1)).json()
    assert {k: first[k] for k in ORIGINAL} == ORIGINAL
    second = gm.get(lore_path(world, entry["id"], "revisions", 2)).json()
    assert (second["summary"], second["gm_secret"]) == ("Second", ORIGINAL["gm_secret"])
    assert gm.get(lore_path(world, entry["id"], "revisions", 9)).status_code == 404


def test_restore_is_a_new_revision_and_keeps_history(
    app: FastAPI, world: World, db: Session
) -> None:
    entry = create(app, world)
    patch(app, world, entry["id"], 1, summary="Bad edit", title="Wrong")
    gm, token = signed_in(app, "gm")
    pub = gm.post(
        f"{API}/campaigns/{world.campaign_a}/publications",
        json={
            "source_id": entry["id"],
            "expected_source_revision": 2,
            "fields": ["summary"],
            "audience": "all_players",
        },
        headers=op(uuid.uuid4(), token),
    ).json()

    r = gm.post(
        lore_path(world, entry["id"], "restore"),
        json={"expected_revision": 2, "to_revision": 1},
        headers=op(uuid.uuid4(), token),
    )
    assert r.status_code == 200, r.text
    assert (r.json()["revision"], r.json()["title"], r.json()["summary"]) == (
        3,
        "Old Mill",
        "A ruined mill",
    )
    listing = gm.get(lore_path(world, entry["id"], "revisions")).json()
    assert [(x["revision"], x["kind"], x["restored_from"]) for x in listing] == [
        (1, "create", None),
        (2, "update", None),
        (3, "restore", 1),
    ]
    assert gm.get(lore_path(world, entry["id"], "revisions", 2)).json()["title"] == "Wrong"
    assert count(db, AuditEvent, AuditEvent.action == "lore_entry.restored") == 1
    pub_now = gm.get(f"{API}/campaigns/{world.campaign_a}/publications/{pub['id']}").json()
    assert pub_now["stale"] is True  # publication is separate: the GM republishes explicitly


def test_restore_checks_the_expected_revision_and_target(app: FastAPI, world: World) -> None:
    entry = create(app, world)
    patch(app, world, entry["id"], 1, summary="x")
    gm, token = signed_in(app, "gm")
    path = lore_path(world, entry["id"], "restore")
    stale = gm.post(
        path, json={"expected_revision": 1, "to_revision": 1}, headers=op(uuid.uuid4(), token)
    )
    assert stale.status_code == 409
    missing = gm.post(
        path, json={"expected_revision": 2, "to_revision": 7}, headers=op(uuid.uuid4(), token)
    )
    assert missing.status_code == 404
    current = gm.post(
        path, json={"expected_revision": 2, "to_revision": 2}, headers=op(uuid.uuid4(), token)
    )
    assert (current.status_code, current.json()["error"]["code"]) == (422, "nothing_to_restore")
    assert gm.get(lore_path(world, entry["id"])).json()["revision"] == 2  # no new revision


def test_history_is_gm_only(app: FastAPI, world: World) -> None:
    entry = create(app, world)
    for name, expected in (("alice", 403), ("oscar", 404), ("carol", 404)):
        client, token = signed_in(app, name)
        assert client.get(lore_path(world, entry["id"], "revisions")).status_code == expected
        assert client.get(lore_path(world, entry["id"], "revisions", 1)).status_code == expected
        restore = client.post(
            lore_path(world, entry["id"], "restore"),
            json={"expected_revision": 1, "to_revision": 1},
            headers=op(uuid.uuid4(), token),
        )
        assert restore.status_code == expected
        assert SECRET_MARKER not in restore.text
