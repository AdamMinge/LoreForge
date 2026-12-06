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
from tests.helpers import csrf, signed_in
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
