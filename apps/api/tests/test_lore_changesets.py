"""P0-04 T3: atomic multi-entry change sets (REL-03)."""

import threading
import uuid
from typing import Any

import httpx2
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Session

from loreforge_api.lore.models import LoreEntry, LoreEntryRevision
from tests.helpers import csrf, signed_in
from tests.world import SECRET_MARKER, World

API = "/api/v1"


def entries(app: FastAPI, campaign: uuid.UUID, *titles: str) -> list[str]:
    gm, token = signed_in(app, "gm")
    ids = []
    for title in titles:
        r = gm.post(
            f"{API}/campaigns/{campaign}/lore",
            json={"title": title, "gm_secret": f"{SECRET_MARKER} {title}"},
            headers=csrf(token),
        )
        assert r.status_code == 201, r.text
        ids.append(r.json()["id"])
    return ids


def submit(
    app: FastAPI, world: World, operations: list[dict[str, Any]], key: uuid.UUID | None = None
) -> httpx2.Response:
    gm, token = signed_in(app, "gm")
    return gm.post(
        f"{API}/campaigns/{world.campaign_a}/lore/changesets",
        json={"operations": operations},
        headers={**csrf(token), "Operation-Id": str(key or uuid.uuid4())},
    )


def state(db: Session) -> list[tuple[str, int]]:
    db.expire_all()
    return [(e.title, e.revision) for e in db.scalars(select(LoreEntry).order_by(LoreEntry.title))]


def revision_rows(db: Session) -> int:
    return len(db.scalars(select(LoreEntryRevision.id)).all())


def test_all_operations_commit_together(app: FastAPI, world: World, db: Session) -> None:
    a, b = entries(app, world.campaign_a, "A", "B")
    r = submit(
        app,
        world,
        [
            {"entry_id": a, "expected_revision": 1, "title": "A2"},
            {"entry_id": b, "expected_revision": 1, "summary": "B summary"},
        ],
    )
    assert r.status_code == 200, r.text
    assert [(e["title"], e["revision"]) for e in r.json()["entries"]] == [("A2", 2), ("B", 2)]
    assert state(db) == [("A2", 2), ("B", 2)]
    assert revision_rows(db) == 4


def test_a_stale_operation_rolls_back_the_whole_change_set(
    app: FastAPI, world: World, db: Session
) -> None:
    a, b = entries(app, world.campaign_a, "A", "B")
    before = revision_rows(db)
    r = submit(
        app,
        world,
        [
            {"entry_id": a, "expected_revision": 1, "title": "A2"},
            {"entry_id": b, "expected_revision": 5, "title": "B2"},
        ],
    )
    assert r.status_code == 409
    error = r.json()["error"]
    assert error["code"] == "revision_conflict"
    assert error["fields"] == [
        {
            "loc": ["body", "operations", 1, "expected_revision"],
            "type": "revision_conflict",
            "message": "This entry changed since it was read.",
        }
    ]
    assert SECRET_MARKER not in r.text
    assert state(db) == [("A", 1), ("B", 1)]
    assert revision_rows(db) == before


def test_an_unknown_or_foreign_entry_rolls_back_and_is_identified_safely(
    app: FastAPI, world: World, db: Session
) -> None:
    (a,) = entries(app, world.campaign_a, "A")
    (foreign,) = entries(app, world.campaign_b, "Z")
    for bad in (foreign, str(uuid.uuid4())):
        r = submit(
            app,
            world,
            [
                {"entry_id": a, "expected_revision": 1, "title": "A2"},
                {"entry_id": bad, "expected_revision": 1, "title": "x"},
            ],
        )
        assert r.status_code == 422
        assert r.json()["error"]["code"] == "changeset_invalid"
        assert r.json()["error"]["fields"][0]["loc"] == ["body", "operations", 1, "entry_id"]
        assert "Z" not in r.json()["error"]["message"]
    assert state(db) == [("A", 1), ("Z", 1)]


def test_an_entry_may_appear_only_once(app: FastAPI, world: World, db: Session) -> None:
    (a,) = entries(app, world.campaign_a, "A")
    r = submit(
        app,
        world,
        [
            {"entry_id": a, "expected_revision": 1, "title": "A2"},
            {"entry_id": a, "expected_revision": 2, "title": "A3"},
        ],
    )
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "changeset_invalid"
    assert state(db) == [("A", 1)]


def test_change_set_size_and_shape_are_validated(app: FastAPI, world: World) -> None:
    (a,) = entries(app, world.campaign_a, "A")
    assert submit(app, world, []).status_code == 422
    too_many = [{"entry_id": a, "expected_revision": 1, "title": "x"}] * 51
    assert submit(app, world, too_many).status_code == 422
    no_change = [{"entry_id": a, "expected_revision": 1}]
    assert submit(app, world, no_change).status_code == 422


def test_change_set_replays_once(app: FastAPI, world: World, db: Session) -> None:
    a, b = entries(app, world.campaign_a, "A", "B")
    ops = [
        {"entry_id": a, "expected_revision": 1, "title": "A2"},
        {"entry_id": b, "expected_revision": 1, "title": "B2"},
    ]
    key = uuid.uuid4()
    first = submit(app, world, ops, key)
    second = submit(app, world, ops, key)
    assert (first.status_code, second.status_code) == (200, 200)
    assert second.headers["Operation-Replayed"] == "true"
    assert second.json() == first.json()
    assert state(db) == [("A2", 2), ("B2", 2)]


def test_concurrent_overlapping_change_sets_do_not_deadlock(
    app: FastAPI, world: World, db: Session
) -> None:
    a, b = entries(app, world.campaign_a, "A", "B")
    orders = [[a, b], [b, a]]  # opposite order: locks must still be taken consistently
    barrier = threading.Barrier(2)
    statuses: list[int] = []

    def run(order: list[str]) -> None:
        barrier.wait()
        r = submit(
            app, world, [{"entry_id": i, "expected_revision": 1, "summary": "x"} for i in order]
        )
        statuses.append(r.status_code)

    threads = [threading.Thread(target=run, args=(o,)) for o in orders]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15)
    assert sorted(statuses) == [200, 409]
    assert state(db) == [("A", 2), ("B", 2)]
    history = db.execute(
        select(LoreEntryRevision.entry_id, LoreEntryRevision.revision, LoreEntryRevision.summary)
    ).all()
    assert sorted((str(e), r, s) for e, r, s in history) == sorted(
        [(a, 1, ""), (a, 2, "x"), (b, 1, ""), (b, 2, "x")]
    )  # exactly the winner's revisions; nothing from the loser


def test_change_sets_are_gm_only(app: FastAPI, world: World) -> None:
    (a,) = entries(app, world.campaign_a, "A")
    for name, expected in (("alice", 403), ("oscar", 404)):
        client, token = signed_in(app, name)
        r = client.post(
            f"{API}/campaigns/{world.campaign_a}/lore/changesets",
            json={"operations": [{"entry_id": a, "expected_revision": 1, "title": "x"}]},
            headers=csrf(token),
        )
        assert r.status_code == expected
