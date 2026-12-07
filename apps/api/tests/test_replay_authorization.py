"""P0-04 review #1: a replay re-checks the *current* actor's authorization.

Players have no shared-state mutations today, so the test sets up the dangerous case
directly: a committed operation row whose actor is now a player (as after a GM is
demoted). Replaying it must give the player's normal 403/404, never the GM view.
"""

import uuid
from collections.abc import Callable
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI
from sqlalchemy import update
from sqlalchemy.orm import Session

from loreforge_api.operations.models import Operation
from tests.helpers import csrf, signed_in
from tests.world import SECRET_MARKER, World

API = "/api/v1"


def _send(
    app: FastAPI, name: str, method: str, path: str, body: dict[str, Any], key: uuid.UUID
) -> httpx2.Response:
    client, token = signed_in(app, name)
    return client.request(
        method, path, json=body, headers={**csrf(token), "Operation-Id": str(key)}
    )


def _entry(app: FastAPI, world: World) -> dict[str, Any]:
    r = _send(
        app,
        "gm",
        "POST",
        f"{API}/campaigns/{world.campaign_a}/lore",
        {"title": "Mill", "gm_secret": f"{SECRET_MARKER} vampire"},
        uuid.uuid4(),
    )
    assert r.status_code == 201
    entry: dict[str, Any] = r.json()
    return entry


Request = tuple[str, str, dict[str, Any]]
Setup = Callable[[FastAPI, World], Request]


def lore_create(app: FastAPI, world: World) -> Request:
    body = {"title": "New", "gm_secret": f"{SECRET_MARKER} x"}
    return "POST", f"{API}/campaigns/{world.campaign_a}/lore", body


def lore_update(app: FastAPI, world: World) -> Request:
    entry = _entry(app, world)
    path = f"{API}/campaigns/{world.campaign_a}/lore/{entry['id']}"
    return "PATCH", path, {"expected_revision": 1, "summary": "s"}


def lore_restore(app: FastAPI, world: World) -> Request:
    entry = _entry(app, world)
    lore = f"{API}/campaigns/{world.campaign_a}/lore/{entry['id']}"
    _send(app, "gm", "PATCH", lore, {"expected_revision": 1, "summary": "s"}, uuid.uuid4())
    return "POST", f"{lore}/restore", {"expected_revision": 2, "to_revision": 1}


def lore_changeset(app: FastAPI, world: World) -> Request:
    entry = _entry(app, world)
    body = {"operations": [{"entry_id": entry["id"], "expected_revision": 1, "summary": "s"}]}
    return "POST", f"{API}/campaigns/{world.campaign_a}/lore/changesets", body


def lore_relation(app: FastAPI, world: World) -> Request:
    a, b = _entry(app, world), _entry(app, world)
    body = {"from_entry_id": a["id"], "to_entry_id": b["id"], "label": "near"}
    return "POST", f"{API}/campaigns/{world.campaign_a}/lore/relations", body


def publication_publish(app: FastAPI, world: World) -> Request:
    entry = _entry(app, world)
    body = {"source_id": entry["id"], "expected_source_revision": 1, "audience": "all_players"}
    return "POST", f"{API}/campaigns/{world.campaign_a}/publications", body


def character_create(app: FastAPI, world: World) -> Request:
    return "POST", f"{API}/campaigns/{world.campaign_a}/characters", {"name": "NPC"}


@pytest.mark.parametrize(
    "setup",
    [
        lore_create,
        lore_update,
        lore_restore,
        lore_changeset,
        lore_relation,
        publication_publish,
        character_create,
    ],
)
def test_a_campaign_replay_by_a_demoted_actor_is_denied(
    app: FastAPI, world: World, db: Session, setup: Setup
) -> None:
    method, path, body = setup(app, world)
    key = uuid.uuid4()
    first = _send(app, "gm", method, path, body, key)
    assert first.status_code in (200, 201), first.text
    db.execute(
        update(Operation).where(Operation.operation_id == key).values(actor_account_id=world.alice)
    )
    db.commit()
    replay = _send(app, "alice", method, path, body, key)
    assert replay.status_code in (403, 404)  # 404 where players may not learn existence
    assert SECRET_MARKER not in replay.text
    assert "Operation-Replayed" not in replay.headers


def test_a_campaign_create_replay_by_a_player_of_that_campaign_is_denied(
    app: FastAPI, world: World, db: Session
) -> None:
    body = {"name": "Mine"}
    key = uuid.uuid4()
    assert _send(app, "gm", "POST", f"{API}/campaigns", body, key).status_code == 201
    # The operation now names alice and points at campaign A, where she is only a player.
    db.execute(
        update(Operation)
        .where(Operation.operation_id == key)
        .values(
            actor_account_id=world.alice,
            scope=f"account:{world.alice}",
            result_id=world.campaign_a,
        )
    )
    db.commit()
    replay = _send(app, "alice", "POST", f"{API}/campaigns", body, key)
    assert replay.status_code == 403
    assert "gm_notes" not in replay.text
