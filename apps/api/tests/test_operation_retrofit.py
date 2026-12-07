"""P0-04 T4: every shared-state mutation is an idempotent operation (REL-01)."""

import io
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from loreforge_api.audit import AuditEvent
from loreforge_api.operations.http import operation_key
from tests.helpers import browser, csrf, signed_in
from tests.world import World

API = "/api/v1"
# Own single-use / session semantics instead of operation IDs (ADR-0007).
EXEMPT = {f"{API}/auth/login", f"{API}/auth/logout", f"{API}/invitations/redeem"}


def _calls(dependant: object) -> set[object]:
    calls: set[object] = set()
    stack = [dependant]
    while stack:
        current = stack.pop()
        calls.add(getattr(current, "call", None))
        stack.extend(getattr(current, "dependencies", []))
    return calls


def test_every_unsafe_route_requires_an_operation_id(app: FastAPI) -> None:
    unsafe = [
        (ctx.path, ctx.route)
        for ctx in iter_route_contexts(app.routes)
        if isinstance(ctx.route, APIRoute)
        and (ctx.methods or set()) & {"POST", "PUT", "PATCH", "DELETE"}
    ]
    assert len(unsafe) >= 20
    missing = [
        path
        for path, route in unsafe
        if path not in EXEMPT
        and not (path or "").endswith("/preview")  # read-only render, persists nothing
        and operation_key not in _calls(route.dependant)
    ]
    assert missing == []


@dataclass(frozen=True)
class Ids:
    entry: str
    publication: str
    invitation: str


@pytest.fixture
def ids(app: FastAPI, world: World) -> Ids:
    gm, token = signed_in(app, "gm")
    a = world.campaign_a
    entry = gm.post(f"{API}/campaigns/{a}/lore", json={"title": "E"}, headers=csrf(token)).json()
    pub = gm.post(
        f"{API}/campaigns/{a}/publications",
        json={"source_id": entry["id"], "expected_source_revision": 1, "audience": "all_players"},
        headers=csrf(token),
    ).json()
    invitation = gm.post(f"{API}/campaigns/{a}/invitations", json={}, headers=csrf(token)).json()
    return Ids(entry["id"], pub["id"], invitation["id"])


def _png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (2, 2)).save(out, format="PNG")
    return out.getvalue()


Call = Callable[[TestClient, dict[str, str], World, Ids], Any]

MUTATIONS: dict[str, Call] = {
    "campaign.create": lambda c, h, w, i: c.post(
        f"{API}/campaigns", json={"name": "New"}, headers=h
    ),
    "invitation.create": lambda c, h, w, i: c.post(
        f"{API}/campaigns/{w.campaign_a}/invitations", json={}, headers=h
    ),
    "invitation.revoke": lambda c, h, w, i: c.post(
        f"{API}/campaigns/{w.campaign_a}/invitations/{i.invitation}/revoke", headers=h
    ),
    "member.revoke": lambda c, h, w, i: c.post(
        f"{API}/campaigns/{w.campaign_a}/members/{w.membership_bob}/revoke", headers=h
    ),
    "character.create": lambda c, h, w, i: c.post(
        f"{API}/campaigns/{w.campaign_a}/characters", json={"name": "NPC"}, headers=h
    ),
    "character.assign": lambda c, h, w, i: c.post(
        f"{API}/campaigns/{w.campaign_a}/characters/{w.npc_a}/assignments",
        json={"account_id": str(w.alice)},
        headers=h,
    ),
    "publication.publish": lambda c, h, w, i: c.post(
        f"{API}/campaigns/{w.campaign_a}/publications",
        json={"source_id": i.entry, "expected_source_revision": 1, "audience": "all_players"},
        headers=h,
    ),
    "publication.republish": lambda c, h, w, i: c.post(
        f"{API}/campaigns/{w.campaign_a}/publications/{i.publication}/republish",
        json={"expected_revision": 1, "expected_source_revision": 1, "audience": "all_players"},
        headers=h,
    ),
    "publication.audience": lambda c, h, w, i: c.post(
        f"{API}/campaigns/{w.campaign_a}/publications/{i.publication}/audience",
        json={
            "expected_revision": 1,
            "audience": "selected",
            "membership_ids": [str(w.membership_alice)],
        },
        headers=h,
    ),
    "publication.unpublish": lambda c, h, w, i: c.post(
        f"{API}/campaigns/{w.campaign_a}/publications/{i.publication}/unpublish",
        json={"expected_revision": 1},
        headers=h,
    ),
    "asset.upload": lambda c, h, w, i: c.post(
        f"{API}/campaigns/{w.campaign_a}/assets",
        params={"label": "Map"},
        content=_png(),
        headers={**h, "Content-Type": "image/png"},
    ),
}


def _audit_count(db: Session) -> int:
    db.expire_all()
    return db.scalar(select(func.count()).select_from(AuditEvent)) or 0


@pytest.mark.parametrize("name", sorted(MUTATIONS))
def test_mutation_replays_with_exactly_one_effect(
    app: FastAPI, world: World, ids: Ids, db: Session, name: str
) -> None:
    gm, token = signed_in(app, "gm")
    headers = {**csrf(token), "Operation-Id": str(uuid.uuid4())}
    first = MUTATIONS[name](gm, headers, world, ids)
    assert first.status_code in (200, 201), first.text
    audits = _audit_count(db)
    second = MUTATIONS[name](gm, headers, world, ids)
    assert second.status_code == first.status_code, second.text
    assert second.headers.get("Operation-Replayed") == "true"
    assert _audit_count(db) == audits  # no second effect
    body = second.json()
    if name == "invitation.create":
        assert body["id"] == first.json()["id"]
        assert body["token"] is None  # the secret is shown once only, never replayed
    elif "id" in body:
        assert body["id"] == first.json()["id"]


@pytest.mark.parametrize("name", sorted(MUTATIONS))
def test_mutation_without_operation_id_is_refused(
    app: FastAPI, world: World, ids: Ids, name: str
) -> None:
    gm, token = signed_in(app, "gm")
    r = MUTATIONS[name](gm, {**csrf(token), "Operation-Id": ""}, world, ids)
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "operation_id_required"


def _replays_once(app: FastAPI, db: Session, send: Callable[[uuid.UUID], Any]) -> Any:
    key = uuid.uuid4()
    first = send(key)
    assert first.status_code in (200, 201), first.text
    audits = _audit_count(db)
    second = send(key)
    assert (second.status_code, second.headers.get("Operation-Replayed")) == (
        first.status_code,
        "true",
    )
    assert second.json() == first.json()  # nothing changed in between
    assert _audit_count(db) == audits
    return second


def test_reinstate_relation_and_restore_replay_once(
    app: FastAPI, world: World, ids: Ids, db: Session
) -> None:
    gm, token = signed_in(app, "gm")
    a = f"{API}/campaigns/{world.campaign_a}"

    def h(key: uuid.UUID) -> dict[str, str]:
        return {**csrf(token), "Operation-Id": str(key)}

    gm.post(f"{a}/members/{world.membership_bob}/revoke", headers=h(uuid.uuid4()))
    reinstated = _replays_once(
        app, db, lambda k: gm.post(f"{a}/members/{world.membership_bob}/reinstate", headers=h(k))
    )
    assert reinstated.json()["status"] == "active"

    other = gm.post(f"{a}/lore", json={"title": "F"}, headers=h(uuid.uuid4())).json()
    relation = {"from_entry_id": ids.entry, "to_entry_id": other["id"], "label": "near"}
    _replays_once(app, db, lambda k: gm.post(f"{a}/lore/relations", json=relation, headers=h(k)))

    gm.patch(
        f"{a}/lore/{ids.entry}",
        json={"expected_revision": 1, "title": "E2"},
        headers=h(uuid.uuid4()),
    )
    restore = {"expected_revision": 2, "to_revision": 1}
    restored = _replays_once(
        app, db, lambda k: gm.post(f"{a}/lore/{ids.entry}/restore", json=restore, headers=h(k))
    )
    assert (restored.json()["revision"], restored.json()["title"]) == (3, "E")


def test_an_upload_key_cannot_be_reused_for_other_bytes_or_label(
    app: FastAPI, world: World, db: Session
) -> None:
    gm, token = signed_in(app, "gm")
    headers = {**csrf(token), "Operation-Id": str(uuid.uuid4()), "Content-Type": "image/png"}
    path = f"{API}/campaigns/{world.campaign_a}/assets"
    assert (
        gm.post(path, params={"label": "Map"}, content=_png(), headers=headers).status_code == 201
    )
    other = io.BytesIO()
    Image.new("RGB", (3, 3)).save(other, format="PNG")
    for params, content in (({"label": "Map"}, other.getvalue()), ({"label": "Other"}, _png())):
        r = gm.post(path, params=params, content=content, headers=headers)
        assert (r.status_code, r.json()["error"]["code"]) == (409, "operation_id_reused")


NIL = "00000000-0000-0000-0000-000000000000"


@pytest.mark.parametrize(
    "header",
    [
        NIL,
        "{6f1c3a9e-5d4b-4c1a-9e2f-0a1b2c3d4e5f}",
        "urn:uuid:6f1c3a9e-5d4b-4c1a-9e2f-0a1b2c3d4e5f",
        "6f1c3a9e5d4b4c1a9e2f0a1b2c3d4e5f",
        "+6f1c3a9e-5d4b-4c1a-9e2f-0a1b2c3d4e5f",
        "6f1c3a9e-5d4b-4c1a-9e2f-0a1b2c3d4e5f0",
        "6f1c3a9e_5d4b-4c1a-9e2f-0a1b2c3d4e5f",
    ],
)
def test_only_canonical_non_nil_uuids_are_operation_ids(
    app: FastAPI, world: World, header: str
) -> None:
    gm, token = signed_in(app, "gm")
    r = gm.post(
        f"{API}/campaigns/{world.campaign_a}/characters",
        json={"name": "NPC"},
        headers={**csrf(token), "Operation-Id": header},
    )
    assert (r.status_code, r.json()["error"]["code"]) == (422, "operation_id_required")
    assert header not in r.text


def test_canonical_uppercase_operation_id_is_accepted(app: FastAPI, world: World) -> None:
    gm, token = signed_in(app, "gm")
    r = gm.post(
        f"{API}/campaigns/{world.campaign_a}/characters",
        json={"name": "NPC"},
        headers={**csrf(token), "Operation-Id": str(uuid.uuid4()).upper()},
    )
    assert r.status_code == 201


def test_the_contract_documents_the_operation_id_header(app: FastAPI) -> None:
    schema = app.openapi()
    for path, methods in schema["paths"].items():
        for method, operation in methods.items():
            if method not in ("post", "put", "patch", "delete"):
                continue
            documented = any(
                p.get("in") == "header" and p.get("name") == "Operation-Id"
                for p in operation.get("parameters", [])
            )
            exempt = f"{path}" in EXEMPT or path.endswith("/preview")
            assert documented != exempt, f"{method.upper()} {path}"


def test_an_anonymous_upload_without_a_key_is_401_not_422(app: FastAPI, world: World) -> None:
    r = browser(app).post(
        f"{API}/campaigns/{world.campaign_a}/assets",
        params={"label": "x"},
        content=_png(),
        headers={"Content-Type": "image/png", "Operation-Id": ""},
    )
    assert r.status_code == 401
