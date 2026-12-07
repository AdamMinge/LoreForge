"""P0-05 T2: server-authoritative dice rolls and labelled manual reports (MEC-01)."""

import uuid
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from loreforge_api.config import Settings
from loreforge_api.main import create_app
from loreforge_api.mechanics.models import DiceRoll
from loreforge_api.mechanics.rules.dice import ScriptedDice
from tests.helpers import csrf, signed_in
from tests.world import World

API = "/api/v1"


class NoDice:
    """A source that must never be used (replays and manual reports)."""

    def die(self, sides: int) -> int:
        raise AssertionError("dice were rolled")


def rolls_path(world: World, campaign: uuid.UUID | None = None, *parts: str) -> str:
    return "/".join([f"{API}/campaigns/{campaign or world.campaign_a}/rolls", *parts])


def post(
    app: FastAPI,
    name: str,
    path: str,
    body: dict[str, Any],
    key: uuid.UUID | None = None,
) -> httpx2.Response:
    client, token = signed_in(app, name)
    return client.post(
        path, json=body, headers={**csrf(token), "Operation-Id": str(key or uuid.uuid4())}
    )


def roll_count(db: Session) -> int:
    db.expire_all()
    return db.scalar(select(func.count()).select_from(DiceRoll)) or 0


def test_the_server_rolls_and_stores_every_die(app: FastAPI, world: World, db: Session) -> None:
    app.state.dice = ScriptedDice([3, 5])
    r = post(app, "alice", rolls_path(world), {"expression": "2d6+3"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert {k: body[k] for k in ("kind", "expression", "dice", "modifier", "total")} == {
        "kind": "server",
        "expression": "2d6+3",
        "dice": [3, 5],
        "modifier": 3,
        "total": 11,
    }
    assert body["rules_version"] == "core-0.1"
    assert body["actor_account_id"] == str(world.alice)
    stored = db.get(DiceRoll, uuid.UUID(body["id"]))
    assert stored is not None
    assert (stored.dice, stored.total, stored.kind) == ([3, 5], 11, "server")


def test_a_replay_returns_the_original_dice_and_never_rerolls(
    app: FastAPI, db_settings: Settings, world: World, db: Session
) -> None:
    app.state.dice = ScriptedDice([17])
    key = uuid.uuid4()
    first = post(app, "alice", rolls_path(world), {"expression": "1d20"}, key)
    app.state.dice = NoDice()
    again = post(app, "alice", rolls_path(world), {"expression": "1d20"}, key)
    assert again.status_code == 201
    assert again.headers["Operation-Replayed"] == "true"
    assert again.json() == first.json()

    restarted = create_app(db_settings)
    restarted.state.dice = NoDice()
    try:
        after_restart = post(restarted, "alice", rolls_path(world), {"expression": "1d20"}, key)
    finally:
        restarted.state.engine.dispose()
    assert after_restart.json()["dice"] == [17]
    assert roll_count(db) == 1


@pytest.mark.parametrize(
    "smuggled",
    [{"total": 20}, {"dice": [20]}, {"kind": "server"}, {"modifier": 5}, {"result": 20}],
)
def test_a_client_cannot_supply_any_part_of_a_server_result(
    app: FastAPI, world: World, db: Session, smuggled: dict[str, Any]
) -> None:
    app.state.dice = NoDice()
    r = post(app, "alice", rolls_path(world), {"expression": "1d20", **smuggled})
    assert r.status_code == 422
    assert roll_count(db) == 0


@pytest.mark.parametrize("expression", ["1d7", "101d6", "1d20+1d6", "<script>", "9" * 40])
def test_invalid_expressions_are_refused_without_echo(
    app: FastAPI, world: World, db: Session, expression: str
) -> None:
    app.state.dice = NoDice()
    r = post(app, "alice", rolls_path(world), {"expression": expression})
    assert r.status_code == 422
    error = r.json()["error"]
    assert error["code"] in ("invalid_dice_expression", "validation_error")
    error.pop("request_id")  # random hex: may contain e.g. "1d7" by chance
    assert expression not in str(error)
    assert roll_count(db) == 0


def test_a_physical_roll_is_a_labelled_report_not_a_server_roll(app: FastAPI, world: World) -> None:
    app.state.dice = NoDice()
    r = post(
        app,
        "alice",
        rolls_path(world, None, "manual"),
        {"expression": "1d20+2", "declared_total": 17},
    )
    assert r.status_code == 201, r.text
    assert {k: r.json()[k] for k in ("kind", "expression", "dice", "total")} == {
        "kind": "manual",
        "expression": "1d20+2",
        "dice": [],
        "total": 17,
    }
    bare = post(app, "alice", rolls_path(world, None, "manual"), {"declared_total": -3})
    assert (bare.status_code, bare.json()["kind"], bare.json()["expression"]) == (
        201,
        "manual",
        None,
    )


@pytest.mark.parametrize("total", [2, 23, 10_001])
def test_an_impossible_declared_total_is_refused(app: FastAPI, world: World, total: int) -> None:
    r = post(
        app,
        "alice",
        rolls_path(world, None, "manual"),
        {"expression": "1d20+2", "declared_total": total},
    )
    assert r.status_code == 422


def test_players_see_their_own_rolls_and_the_gm_sees_all(app: FastAPI, world: World) -> None:
    app.state.dice = ScriptedDice([4, 6])
    mine = post(app, "alice", rolls_path(world), {"expression": "1d6"}).json()
    bobs = post(app, "bob", rolls_path(world), {"expression": "1d6"}).json()

    def listed(name: str) -> list[str]:
        client, _ = signed_in(app, name)
        r = client.get(rolls_path(world))
        assert r.status_code == 200
        return [roll["id"] for roll in r.json()]

    assert listed("alice") == [mine["id"]]
    assert listed("bob") == [bobs["id"]]
    assert sorted(listed("gm")) == sorted([mine["id"], bobs["id"]])
    for outsider in ("oscar", "carol"):
        client, _ = signed_in(app, outsider)
        assert client.get(rolls_path(world)).status_code == 404


def test_a_roll_may_name_only_an_assigned_character(app: FastAPI, world: World) -> None:
    app.state.dice = ScriptedDice([1, 2, 3, 4])
    own = post(
        app, "alice", rolls_path(world), {"expression": "1d4", "character_id": str(world.pc_alice)}
    )
    assert (own.status_code, own.json()["character_id"]) == (201, str(world.pc_alice))
    for other in (world.pc_bob, world.npc_a, world.pc_carol, uuid.uuid4()):
        r = post(app, "alice", rolls_path(world), {"expression": "1d4", "character_id": str(other)})
        assert r.status_code == 403
        assert r.json()["error"]["code"] == "character_not_assigned"
    gm_npc = post(
        app, "gm", rolls_path(world), {"expression": "1d4", "character_id": str(world.npc_a)}
    )
    assert gm_npc.status_code == 201
    for foreign in (world.pc_carol, uuid.uuid4()):
        r = post(app, "gm", rolls_path(world), {"expression": "1d4", "character_id": str(foreign)})
        assert (r.status_code, r.json()["error"]["code"]) == (422, "invalid_character")


def test_outsiders_and_revoked_members_cannot_roll_or_replay(
    app: FastAPI, world: World, db: Session
) -> None:
    app.state.dice = ScriptedDice([5])
    key = uuid.uuid4()
    assert post(app, "alice", rolls_path(world), {"expression": "1d6"}, key).status_code == 201
    app.state.dice = NoDice()
    assert post(app, "oscar", rolls_path(world), {"expression": "1d6"}).status_code == 404
    gm, token = signed_in(app, "gm")
    revoke = gm.post(
        f"{API}/campaigns/{world.campaign_a}/members/{world.membership_alice}/revoke",
        headers={**csrf(token), "Operation-Id": str(uuid.uuid4())},
    )
    assert revoke.status_code == 200
    assert post(app, "alice", rolls_path(world), {"expression": "1d6"}, key).status_code == 404
    assert roll_count(db) == 1


def test_rolls_are_append_only(app: FastAPI, world: World, db: Session) -> None:
    app.state.dice = ScriptedDice([2])
    post(app, "alice", rolls_path(world), {"expression": "1d6"})
    for statement in ("UPDATE dice_roll SET total = 6", "DELETE FROM dice_roll"):
        with pytest.raises(DBAPIError, match="append-only"):
            db.execute(text(statement))
        db.rollback()


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("manual", {"declared_total": True}),
        ("manual", {"declared_total": "17"}),
        ("manual", {"declared_total": 17.0}),
    ],
)
def test_numbers_must_be_json_integers(
    app: FastAPI, world: World, db: Session, path: str, body: dict[str, Any]
) -> None:
    r = post(app, "alice", rolls_path(world, None, path), body)
    assert r.status_code == 422
    assert roll_count(db) == 0


def test_every_roll_names_who_rolled_and_for_which_character(app: FastAPI, world: World) -> None:
    app.state.dice = ScriptedDice([2, 3])
    mine = post(
        app, "alice", rolls_path(world), {"expression": "1d4", "character_id": str(world.pc_alice)}
    ).json()
    assert (mine["actor_display_name"], mine["character_name"]) == ("Alice", "PC-Alice")
    post(app, "bob", rolls_path(world, None, "manual"), {"declared_total": 4})
    gm, _ = signed_in(app, "gm")
    listed = {
        (r["actor_display_name"], r["character_name"]) for r in gm.get(rolls_path(world)).json()
    }
    assert listed == {("Alice", "PC-Alice"), ("Bob", None)}
