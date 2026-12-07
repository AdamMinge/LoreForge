"""P0-05 T3: GM encounter commands with append-only mechanical events (MEC-02)."""

import threading
import uuid
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI
from sqlalchemy import Engine, func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from loreforge_api.campaigns.policy import resolve_campaign_access
from loreforge_api.errors import ApiError
from loreforge_api.mechanics.commands import CommandRequest
from loreforge_api.mechanics.encounters import run_command
from loreforge_api.mechanics.models import MechanicalEvent
from loreforge_api.mechanics.rules.dice import ScriptedDice
from loreforge_api.operations.service import claim
from tests.helpers import csrf, signed_in
from tests.world import World

API = "/api/v1"


class NoDice:
    def die(self, sides: int) -> int:
        raise AssertionError("dice were rolled")


def base(world: World) -> str:
    return f"{API}/campaigns/{world.campaign_a}/encounters"


def send(
    app: FastAPI, path: str, body: dict[str, Any], name: str = "gm", key: uuid.UUID | None = None
) -> httpx2.Response:
    client, token = signed_in(app, name)
    return client.post(
        path, json=body, headers={**csrf(token), "Operation-Id": str(key or uuid.uuid4())}
    )


def create(app: FastAPI, world: World, *participants: dict[str, Any]) -> dict[str, Any]:
    r = send(app, base(world), {"name": "Ambush", "participants": list(participants)})
    assert r.status_code == 201, r.text
    created: dict[str, Any] = r.json()
    return created


def command(
    app: FastAPI,
    world: World,
    encounter: dict[str, Any],
    cmd: dict[str, Any],
    expected: int | None = None,
    key: uuid.UUID | None = None,
    name: str = "gm",
) -> httpx2.Response:
    return send(
        app,
        f"{base(world)}/{encounter['id']}/commands",
        {"expected_revision": expected or encounter["revision"], "command": cmd},
        name,
        key,
    )


def ok(r: httpx2.Response) -> dict[str, Any]:
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def p(name: str, hp: int = 20, modifier: int = 0, **extra: Any) -> dict[str, Any]:
    return {"name": name, "hp_max": hp, "initiative_modifier": modifier, **extra}


def pid(encounter: dict[str, Any], name: str) -> str:
    return str(next(x["id"] for x in encounter["participants"] if x["name"] == name))


def names(encounter: dict[str, Any], ids: list[str]) -> list[str]:
    by_id = {x["id"]: x["name"] for x in encounter["participants"]}
    return [by_id[i] for i in ids]


def events(db: Session) -> int:
    db.expire_all()
    return db.scalar(select(func.count()).select_from(MechanicalEvent)) or 0


def set_initiatives(
    app: FastAPI, world: World, enc: dict[str, Any], values: dict[str, int]
) -> dict[str, Any]:
    for name, value in values.items():
        enc = ok(
            command(
                app,
                world,
                enc,
                {"type": "set_initiative", "participant_id": pid(enc, name), "value": value},
            )
        )
    return enc


def test_gm_creates_an_encounter_and_reads_it(app: FastAPI, world: World, db: Session) -> None:
    enc = create(app, world, p("Goblin", 7), p("PC-Alice", 24, character_id=str(world.pc_alice)))
    assert (enc["status"], enc["round"], enc["revision"]) == ("planned", 0, 1)
    goblin = next(x for x in enc["participants"] if x["name"] == "Goblin")
    assert (goblin["hp_current"], goblin["hp_max"], goblin["hp_temp"]) == (7, 7, 0)
    gm, _ = signed_in(app, "gm")
    assert gm.get(f"{base(world)}/{enc['id']}").json() == enc
    log = gm.get(f"{base(world)}/{enc['id']}/events").json()
    assert [e["kind"] for e in log] == ["encounter_created"]
    assert log[0]["rules_version"] == "core-0.1"


def test_participants_are_validated(app: FastAPI, world: World) -> None:
    for bad in (
        {"name": "x", "participants": []},
        {"name": "x", "participants": [p("A", 0)]},
        {"name": "x", "participants": [p("A", 10, hp_current=11)]},
        {"name": "x", "participants": [p("A", 10, modifier=99)]},
    ):
        assert send(app, base(world), bad).status_code == 422
    foreign = send(
        app, base(world), {"name": "x", "participants": [p("Z", character_id=str(world.pc_carol))]}
    )
    assert (foreign.status_code, foreign.json()["error"]["code"]) == (422, "invalid_character")


def test_initiative_order_follows_the_tie_break_convention(app: FastAPI, world: World) -> None:
    enc = create(app, world, p("A", modifier=1), p("B", modifier=3), p("C"), p("D", modifier=3))
    enc = set_initiatives(app, world, enc, {"A": 15, "B": 15, "C": 18, "D": 15})
    enc = ok(
        command(
            app, world, enc, {"type": "set_tie_break", "participant_id": pid(enc, "D"), "value": -1}
        )
    )
    assert names(enc, enc["order"]) == ["C", "D", "B", "A"]


def test_a_rolled_initiative_is_server_side_and_a_replay_never_rerolls(
    app: FastAPI, world: World, db: Session
) -> None:
    enc = create(app, world, p("A", modifier=2))
    app.state.dice = ScriptedDice([14])
    key = uuid.uuid4()
    cmd = {"type": "set_initiative", "participant_id": pid(enc, "A")}
    first = ok(command(app, world, enc, cmd, key=key))
    assert first["participants"][0]["initiative"] == 16
    before = events(db)
    app.state.dice = NoDice()
    again = command(app, world, enc, cmd, key=key)
    assert again.headers["Operation-Replayed"] == "true"
    assert ok(again) == first
    assert events(db) == before
    gm, _ = signed_in(app, "gm")
    last = gm.get(f"{base(world)}/{enc['id']}/events").json()[-1]
    assert last["random"] == {"expression": "1d20+2", "dice": [14], "total": 16}


def test_start_needs_every_initiative(app: FastAPI, world: World) -> None:
    enc = create(app, world, p("A"), p("B"))
    enc = set_initiatives(app, world, enc, {"A": 10})
    r = command(app, world, enc, {"type": "start"})
    assert (r.status_code, r.json()["error"]["code"]) == (422, "initiative_missing")


def test_turns_and_rounds_progress_in_order(app: FastAPI, world: World) -> None:
    enc = create(app, world, p("A"), p("B"), p("C"))
    enc = set_initiatives(app, world, enc, {"A": 5, "B": 20, "C": 10})
    enc = ok(command(app, world, enc, {"type": "start"}))
    seen = []
    for _ in range(4):
        seen.append((enc["round"], names(enc, [enc["current_participant_id"]])[0]))
        enc = ok(command(app, world, enc, {"type": "next_turn"}))
    assert seen == [(1, "B"), (1, "C"), (1, "A"), (2, "B")]
    late = command(
        app, world, enc, {"type": "set_initiative", "participant_id": pid(enc, "A"), "value": 1}
    )
    assert (late.status_code, late.json()["error"]["code"]) == (409, "invalid_state")


def test_hit_point_commands_record_state_before_and_after(app: FastAPI, world: World) -> None:
    enc = create(app, world, p("Orc", 20, hp_current=10))
    orc = pid(enc, "Orc")
    enc = ok(command(app, world, enc, {"type": "temp_hp", "participant_id": orc, "amount": 5}))
    enc = ok(command(app, world, enc, {"type": "damage", "participant_id": orc, "amount": 8}))
    hp = enc["participants"][0]
    assert (hp["hp_current"], hp["hp_temp"]) == (7, 0)
    enc = ok(command(app, world, enc, {"type": "damage", "participant_id": orc, "amount": 50}))
    assert enc["participants"][0]["hp_current"] == 0  # floor; nothing else inferred
    enc = ok(command(app, world, enc, {"type": "heal", "participant_id": orc, "amount": 3}))
    assert enc["participants"][0]["hp_current"] == 3
    gm, _ = signed_in(app, "gm")
    log = gm.get(f"{base(world)}/{enc['id']}/events").json()
    damage = log[2]
    assert damage["kind"] == "damage"
    assert damage["participant_id"] == orc
    assert damage["inputs"] == {"amount": 8}
    assert damage["before"] == {"hp_current": 10, "hp_max": 20, "hp_temp": 5}
    assert damage["after"] == {"hp_current": 7, "hp_max": 20, "hp_temp": 0}
    assert damage["actor_account_id"] == str(world.gm)


def test_an_override_needs_a_reason_and_records_it(app: FastAPI, world: World) -> None:
    enc = create(app, world, p("Orc", 20))
    cmd = {"type": "override_hp", "participant_id": pid(enc, "Orc"), "hp_max": 30, "hp_current": 30}
    assert command(app, world, enc, cmd).status_code == 422
    assert command(app, world, enc, {**cmd, "reason": "   "}).status_code == 422
    enc = ok(command(app, world, enc, {**cmd, "reason": "Misread the stat block"}))
    assert enc["participants"][0]["hp_max"] == 30
    gm, _ = signed_in(app, "gm")
    last = gm.get(f"{base(world)}/{enc['id']}/events").json()[-1]
    assert (last["kind"], last["reason"]) == ("override_hp", "Misread the stat block")
    bad = command(app, world, enc, {**cmd, "hp_current": 31, "reason": "x"})
    assert (bad.status_code, bad.json()["error"]["code"]) == (422, "invalid_hit_points")


def test_a_stale_revision_conflicts_and_changes_nothing(
    app: FastAPI, world: World, db: Session
) -> None:
    enc = create(app, world, p("Orc"))
    ok(command(app, world, enc, {"type": "damage", "participant_id": pid(enc, "Orc"), "amount": 1}))
    before = events(db)
    stale = command(
        app,
        world,
        enc,
        {"type": "damage", "participant_id": pid(enc, "Orc"), "amount": 5},
        expected=1,
    )
    assert (stale.status_code, stale.json()["error"]["code"]) == (409, "revision_conflict")
    assert events(db) == before
    gm, _ = signed_in(app, "gm")
    assert gm.get(f"{base(world)}/{enc['id']}").json()["participants"][0]["hp_current"] == 19


def test_concurrent_commands_have_exactly_one_winner(app: FastAPI, world: World) -> None:
    enc = create(app, world, p("Orc"))
    clients = [signed_in(app, "gm") for _ in range(2)]
    barrier = threading.Barrier(2)
    statuses: list[int] = []

    def hit(index: int) -> None:
        client, token = clients[index]
        barrier.wait()
        r = client.post(
            f"{base(world)}/{enc['id']}/commands",
            json={
                "expected_revision": 1,
                "command": {"type": "damage", "participant_id": pid(enc, "Orc"), "amount": 3},
            },
            headers={**csrf(token), "Operation-Id": str(uuid.uuid4())},
        )
        statuses.append(r.status_code)

    threads = [threading.Thread(target=hit, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
        assert not t.is_alive(), "a command hung"
    assert sorted(statuses) == [200, 409]
    gm, _ = signed_in(app, "gm")
    assert gm.get(f"{base(world)}/{enc['id']}").json()["participants"][0]["hp_current"] == 17


def test_an_ended_encounter_refuses_commands(app: FastAPI, world: World) -> None:
    enc = create(app, world, p("Orc"))
    enc = ok(command(app, world, enc, {"type": "end"}))
    assert enc["status"] == "ended"
    r = command(app, world, enc, {"type": "heal", "participant_id": pid(enc, "Orc"), "amount": 1})
    assert (r.status_code, r.json()["error"]["code"]) == (409, "invalid_state")


def test_unknown_participant_is_refused(app: FastAPI, world: World) -> None:
    enc = create(app, world, p("Orc"))
    other = create(app, world, p("Elf"))
    for target in (pid(other, "Elf"), str(uuid.uuid4())):
        r = command(app, world, enc, {"type": "damage", "participant_id": target, "amount": 1})
        assert (r.status_code, r.json()["error"]["code"]) == (422, "invalid_participant")


def test_players_and_outsiders_cannot_run_or_read_encounters(
    app: FastAPI, world: World, db: Session
) -> None:
    enc = create(app, world, p("Orc"))
    before = events(db)
    orc = pid(enc, "Orc")
    gm, token = signed_in(app, "gm")
    revoke = gm.post(
        f"{API}/campaigns/{world.campaign_a}/members/{world.membership_bob}/revoke",
        headers={**csrf(token), "Operation-Id": str(uuid.uuid4())},
    )
    assert revoke.status_code == 200
    before = events(db)
    app.state.dice = NoDice()
    for name, expected in (("alice", 403), ("oscar", 404), ("carol", 404), ("bob", 404)):
        assert (
            send(app, base(world), {"name": "x", "participants": [p("A")]}, name).status_code
            == expected
        )
        for cmd in (
            {"type": "damage", "participant_id": orc, "amount": 5},
            {"type": "heal", "participant_id": orc, "amount": 5},
            {"type": "temp_hp", "participant_id": orc, "amount": 5},
            {"type": "set_initiative", "participant_id": orc},
            {"type": "set_tie_break", "participant_id": orc, "value": 1},
            {"type": "start"},
            {"type": "next_turn"},
            {"type": "override_hp", "participant_id": orc, "hp_current": 1, "reason": "x"},
            {"type": "end"},
        ):
            assert command(app, world, enc, cmd, name=name).status_code == expected
        client, _ = signed_in(app, name)
        assert client.get(f"{base(world)}/{enc['id']}").status_code == expected
        assert client.get(f"{base(world)}/{enc['id']}/events").status_code == expected
    assert events(db) == before


def test_mechanical_events_are_append_only(app: FastAPI, world: World, db: Session) -> None:
    create(app, world, p("Orc"))
    for statement in ("UPDATE mechanical_event SET reason = 'x'", "DELETE FROM mechanical_event"):
        with pytest.raises(DBAPIError, match="append-only"):
            db.execute(text(statement))
        db.rollback()


def test_a_second_command_waits_for_the_row_lock_then_conflicts(
    app: FastAPI, engine: Engine, world: World
) -> None:
    """Deterministic race: the first command holds the encounter lock while a second one
    with the same expected revision arrives. Without the lock both would apply."""
    enc = create(app, world, p("Orc"))
    request = CommandRequest.model_validate(
        {
            "expected_revision": 1,
            "command": {"type": "damage", "participant_id": pid(enc, "Orc"), "amount": 2},
        }
    )

    def run(session: Session) -> None:
        access = resolve_campaign_access(session, world.gm, world.campaign_a)
        claimed = claim(session, world.gm, f"campaign:{world.campaign_a}", uuid.uuid4(), b"x" * 32)
        run_command(
            session,
            access,
            world.gm,
            uuid.UUID(enc["id"]),
            request,
            source=NoDice(),
            operation_id=claimed.record.id,
        )

    first = Session(engine)
    run(first)  # applied and flushed, not committed: holds the lock
    outcome: dict[str, object] = {}

    def second() -> None:
        with Session(engine) as session:
            try:
                run(session)
                session.commit()
                outcome["result"] = "applied"
            except ApiError as error:
                outcome["result"] = error.code

    thread = threading.Thread(target=second)
    thread.start()
    thread.join(timeout=0.5)
    assert thread.is_alive()  # waiting for the first command's lock
    first.commit()
    first.close()
    thread.join(timeout=10)
    assert outcome["result"] == "revision_conflict"


def log_of(app: FastAPI, world: World, enc: dict[str, Any]) -> list[dict[str, Any]]:
    gm, _ = signed_in(app, "gm")
    log: list[dict[str, Any]] = gm.get(f"{base(world)}/{enc['id']}/events").json()
    return log


def test_each_change_writes_exactly_one_event_numbered_by_revision(
    app: FastAPI, world: World
) -> None:
    enc = create(app, world, p("A"), p("B"))
    enc = set_initiatives(app, world, enc, {"A": 3, "B": 9})
    enc = ok(command(app, world, enc, {"type": "start"}))
    enc = ok(command(app, world, enc, {"type": "next_turn"}))
    log = log_of(app, world, enc)
    assert [e["sequence"] for e in log] == list(range(1, enc["revision"] + 1))
    assert [e["kind"] for e in log] == [
        "encounter_created",
        "set_initiative",
        "set_initiative",
        "start",
        "next_turn",
    ]


def test_failed_commands_write_no_event_and_keep_the_revision(app: FastAPI, world: World) -> None:
    enc = create(app, world, p("A"), p("B"))
    a = pid(enc, "A")
    for cmd, status in (
        ({"type": "damage", "participant_id": str(uuid.uuid4()), "amount": 1}, 422),
        ({"type": "start"}, 422),
        ({"type": "next_turn"}, 409),
        ({"type": "override_hp", "participant_id": a, "hp_current": 50, "reason": "x"}, 422),
        ({"type": "heal", "participant_id": a, "amount": 1}, 422),  # already full: no change
        ({"type": "set_tie_break", "participant_id": a, "value": 0}, 422),  # unchanged
    ):
        assert command(app, world, enc, cmd).status_code == status, cmd
    gm, _ = signed_in(app, "gm")
    assert gm.get(f"{base(world)}/{enc['id']}").json()["revision"] == 1
    assert len(log_of(app, world, enc)) == 1


def test_a_command_that_changes_nothing_is_refused(app: FastAPI, world: World) -> None:
    enc = create(app, world, p("Orc", 20, hp_current=0))
    orc = pid(enc, "Orc")
    for cmd in (
        {"type": "damage", "participant_id": orc, "amount": 3},  # already 0, no temp
        {"type": "override_hp", "participant_id": orc, "hp_current": 0, "reason": "same"},
    ):
        r = command(app, world, enc, cmd)
        assert (r.status_code, r.json()["error"]["code"]) == (422, "no_change")


def test_the_log_alone_reconstructs_participants_and_turns(app: FastAPI, world: World) -> None:
    enc = create(app, world, p("A", 12), p("B", 30, modifier=2))
    enc = set_initiatives(app, world, enc, {"A": 3, "B": 9})
    enc = ok(command(app, world, enc, {"type": "start"}))
    enc = ok(command(app, world, enc, {"type": "next_turn"}))
    created, *_, start, turn = log_of(app, world, enc)
    assert created["after"]["participants"] == [
        {
            "id": x["id"],
            "name": x["name"],
            "character_id": None,
            "initiative_modifier": x["initiative_modifier"],
            "hp_current": x["hp_max"],
            "hp_max": x["hp_max"],
            "hp_temp": 0,
        }
        for x in enc["participants"]
    ]
    b, a = pid(enc, "B"), pid(enc, "A")
    assert (start["after"]["order"], start["after"]["current_participant_id"]) == ([b, a], b)
    assert turn["after"]["current_participant_id"] == a


def test_events_are_listed_in_the_order_they_were_applied(
    app: FastAPI, engine: Engine, world: World
) -> None:
    """A transaction that started earlier but applied later must still be listed later
    (now() is the transaction start, so timestamps cannot order the log)."""
    enc = create(app, world, p("Orc"))
    orc = pid(enc, "Orc")
    late = Session(engine)
    late.execute(text("SELECT 1"))  # its transaction (and now()) starts first
    ok(command(app, world, enc, {"type": "damage", "participant_id": orc, "amount": 1}))
    access = resolve_campaign_access(late, world.gm, world.campaign_a)
    claimed = claim(late, world.gm, f"campaign:{world.campaign_a}", uuid.uuid4(), b"y" * 32)
    request = CommandRequest.model_validate(
        {"expected_revision": 2, "command": {"type": "damage", "participant_id": orc, "amount": 2}}
    )
    run_command(
        late,
        access,
        world.gm,
        uuid.UUID(enc["id"]),
        request,
        source=NoDice(),
        operation_id=claimed.record.id,
    )
    late.commit()
    late.close()
    hp_chain = [
        (e["before"]["hp_current"], e["after"]["hp_current"]) for e in log_of(app, world, enc)[1:]
    ]
    assert hp_chain == [(20, 19), (19, 17)]


@pytest.mark.parametrize(
    "bad",
    [
        {"name": "   ", "participants": [p("A")]},
        {"name": "x", "participants": [p("   ")]},
        {"name": "x", "participants": [{**p("A"), "hp_max": True}]},
        {"name": "x", "participants": [{**p("A"), "hp_max": "20"}]},
    ],
)
def test_names_must_be_visible_and_numbers_strict(
    app: FastAPI, world: World, bad: dict[str, Any]
) -> None:
    assert send(app, base(world), bad).status_code == 422


def test_amounts_must_be_json_integers(app: FastAPI, world: World) -> None:
    enc = create(app, world, p("Orc"))
    for amount in (True, "3", 2.0):
        cmd = {"type": "damage", "participant_id": pid(enc, "Orc"), "amount": amount}
        assert command(app, world, enc, cmd).status_code == 422


def test_a_participant_reference_belongs_to_the_events_encounter(
    app: FastAPI, world: World, db: Session
) -> None:
    enc = create(app, world, p("Orc"))
    other = create(app, world, p("Elf"))
    db.execute(text("ALTER TABLE mechanical_event DISABLE TRIGGER USER"))
    try:
        with pytest.raises(IntegrityError):
            db.execute(
                text("UPDATE mechanical_event SET participant_id = :p WHERE encounter_id = :e"),
                {"p": pid(other, "Elf"), "e": enc["id"]},
            )
    finally:
        db.rollback()
