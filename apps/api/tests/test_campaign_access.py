"""P0-02 authorization: authority matrix and adversarial checks (SEC-01/02/03/06, DOM-03 basis)."""

import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from loreforge_api.audit import AuditEvent
from loreforge_api.campaigns.models import CharacterAssignment, Invitation, Membership
from loreforge_api.security import get_optional_actor
from tests.helpers import PASSWORD, browser, csrf, login
from tests.world import SECRET_MARKER, World

API = "/api/v1"


def signed_in(app: FastAPI, name: str) -> tuple[TestClient, str]:
    client = browser(app)
    return client, login(client, World.email(name))


def invite(app: FastAPI, campaign_id: uuid.UUID, **body: object) -> str:
    gm, token = signed_in(app, "gm")
    response = gm.post(f"{API}/campaigns/{campaign_id}/invitations", json=body, headers=csrf(token))
    assert response.status_code == 201, response.text
    invitation_token = response.json()["token"]
    assert isinstance(invitation_token, str)
    return invitation_token


def new_account(name: str) -> dict[str, str]:
    return {"email": f"{name}@example.test", "password": PASSWORD, "display_name": name}


# --- campaign visibility -------------------------------------------------------------------


def test_campaign_list_is_scoped_per_actor(app: FastAPI, world: World) -> None:
    expected = {
        "gm": {(str(world.campaign_a), "gm"), (str(world.campaign_b), "gm")},
        "gm2": {(str(world.campaign_z), "gm")},
        "alice": {(str(world.campaign_a), "player")},
        "carol": {(str(world.campaign_b), "player")},
        "oscar": set(),
    }
    for name, campaigns in expected.items():
        client, _ = signed_in(app, name)
        body = client.get(f"{API}/campaigns").json()
        assert {(c["id"], c["role"]) for c in body} == campaigns, name


def test_gm_sees_gm_view_and_player_sees_projection(app: FastAPI, world: World) -> None:
    gm, _ = signed_in(app, "gm")
    gm_view = gm.get(f"{API}/campaigns/{world.campaign_a}").json()
    assert gm_view["role"] == "gm"
    assert gm_view["gm_notes"].startswith(SECRET_MARKER)
    alice, _ = signed_in(app, "alice")
    player_view = alice.get(f"{API}/campaigns/{world.campaign_a}").json()
    assert player_view == {"id": str(world.campaign_a), "name": "Campaign A", "role": "player"}


@pytest.mark.parametrize(
    ("actor", "campaign"),
    [
        ("alice", "campaign_b"),
        ("carol", "campaign_a"),
        ("oscar", "campaign_a"),
        ("gm", "campaign_z"),
        ("gm2", "campaign_a"),
    ],
)
def test_inaccessible_campaign_is_indistinguishable_from_missing(
    app: FastAPI, world: World, actor: str, campaign: str
) -> None:
    client, _ = signed_in(app, actor)
    target = getattr(world, campaign)
    hidden = client.get(f"{API}/campaigns/{target}")
    missing = client.get(f"{API}/campaigns/{uuid.uuid4()}")
    assert hidden.status_code == missing.status_code == 404
    assert hidden.json()["error"]["code"] == missing.json()["error"]["code"] == "not_found"
    assert hidden.json()["error"]["message"] == missing.json()["error"]["message"]


def test_unauthenticated_campaign_requests_get_401(app: FastAPI, world: World) -> None:
    client = browser(app)
    for path in (f"{API}/campaigns", f"{API}/campaigns/{world.campaign_a}"):
        assert client.get(path).status_code == 401


def test_malformed_campaign_id_is_rejected_without_detail(app: FastAPI, world: World) -> None:
    client, _ = signed_in(app, "alice")
    response = client.get(f"{API}/campaigns/not-a-uuid")
    assert response.status_code == 422
    assert "not-a-uuid" not in response.text


# --- GM-only operations --------------------------------------------------------------------


def gm_only_requests(world: World) -> list[tuple[str, str, dict[str, object]]]:
    a = world.campaign_a
    return [
        ("POST", f"{API}/campaigns", {"name": "Hijack"}),
        ("POST", f"{API}/campaigns/{a}/invitations", {}),
        ("GET", f"{API}/campaigns/{a}/members", {}),
        ("POST", f"{API}/campaigns/{a}/members/{world.membership_bob}/revoke", {}),
        ("POST", f"{API}/campaigns/{a}/characters", {"name": "Fake"}),
        (
            "POST",
            f"{API}/campaigns/{a}/characters/{world.pc_bob}/assignments",
            {"account_id": str(world.alice)},
        ),
    ]


def test_player_cannot_use_gm_operations(app: FastAPI, world: World, db: Session) -> None:
    alice, token = signed_in(app, "alice")
    audit_before = db.scalar(select(func.count()).select_from(AuditEvent))
    for method, path, body in gm_only_requests(world):
        kwargs: dict[str, object] = {"headers": csrf(token)}
        if method == "POST":
            kwargs["json"] = body
        response = alice.request(method, path, **kwargs)  # type: ignore[arg-type]
        assert response.status_code == 403, (method, path, response.text)
        assert response.json()["error"]["code"] == "forbidden"
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(AuditEvent)) == audit_before
    assert db.get(Membership, world.membership_bob).status == "active"  # type: ignore[union-attr]


def test_outsider_gets_404_for_gm_operations_on_campaign(app: FastAPI, world: World) -> None:
    oscar, token = signed_in(app, "oscar")
    for method, path, body in gm_only_requests(world)[1:]:
        kwargs: dict[str, object] = {"headers": csrf(token)}
        if method == "POST":
            kwargs["json"] = body
        assert oscar.request(method, path, **kwargs).status_code == 404, path  # type: ignore[arg-type]


def test_gm_cannot_reach_other_workspace(app: FastAPI, world: World) -> None:
    gm, token = signed_in(app, "gm")
    z = world.campaign_z
    assert gm.get(f"{API}/campaigns/{z}/characters/{world.pc_z}").status_code == 404
    assert (
        gm.post(f"{API}/campaigns/{z}/invitations", json={}, headers=csrf(token)).status_code == 404
    )


def test_fake_actor_and_role_fields_are_rejected(app: FastAPI, world: World) -> None:
    gm, token = signed_in(app, "gm")
    response = gm.post(
        f"{API}/campaigns",
        json={"name": "X", "owner_account_id": str(world.gm2), "role": "gm"},
        headers=csrf(token),
    )
    assert response.status_code == 422
    fields = {tuple(f["loc"]) for f in response.json()["error"]["fields"]}
    assert ("body", "owner_account_id") in fields


# --- characters -----------------------------------------------------------------------------


def test_player_sees_only_own_character_projection(app: FastAPI, world: World) -> None:
    alice, _ = signed_in(app, "alice")
    a = world.campaign_a
    listing = alice.get(f"{API}/campaigns/{a}/characters").json()
    assert listing == [{"id": str(world.pc_alice), "name": "PC-Alice"}]
    own = alice.get(f"{API}/campaigns/{a}/characters/{world.pc_alice}")
    assert own.json() == {"id": str(world.pc_alice), "name": "PC-Alice"}
    for other in (world.pc_bob, world.npc_a, world.pc_carol, uuid.uuid4()):
        response = alice.get(f"{API}/campaigns/{a}/characters/{other}")
        assert response.status_code == 404, other


def test_character_of_other_campaign_not_reachable_via_own_campaign(
    app: FastAPI, world: World
) -> None:
    gm, _ = signed_in(app, "gm")
    response = gm.get(f"{API}/campaigns/{world.campaign_a}/characters/{world.pc_carol}")
    assert response.status_code == 404


def test_gm_sees_character_gm_view(app: FastAPI, world: World) -> None:
    gm, _ = signed_in(app, "gm")
    body = gm.get(f"{API}/campaigns/{world.campaign_a}/characters/{world.pc_bob}").json()
    assert body["gm_notes"].startswith(SECRET_MARKER)
    assert body["assigned_account_ids"] == [str(world.bob)]


def test_assignment_requires_active_member_of_same_campaign(app: FastAPI, world: World) -> None:
    gm, token = signed_in(app, "gm")
    path = f"{API}/campaigns/{world.campaign_a}/characters/{world.npc_a}/assignments"
    for account in (world.carol, world.oscar, uuid.uuid4()):
        response = gm.post(path, json={"account_id": str(account)}, headers=csrf(token))
        assert response.status_code == 409, account
        assert response.json()["error"]["code"] == "not_an_active_member"
    ok = gm.post(path, json={"account_id": str(world.alice)}, headers=csrf(token))
    assert ok.status_code == 201
    again = gm.post(path, json={"account_id": str(world.alice)}, headers=csrf(token))
    assert again.status_code == 409


# --- invitations ----------------------------------------------------------------------------


def test_invitation_creates_account_and_session_once(app: FastAPI, world: World) -> None:
    token = invite(app, world.campaign_a)
    dave = browser(app)
    response = dave.post(
        f"{API}/invitations/redeem", json={"token": token, "new_account": new_account("dave")}
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["campaign"] == {"id": str(world.campaign_a), "name": "Campaign A", "role": "player"}
    assert "lf_session=" in response.headers["set-cookie"]
    assert dave.get(f"{API}/campaigns/{world.campaign_a}").json()["role"] == "player"
    # Single use, also for a different person.
    eve = browser(app)
    replay = eve.post(
        f"{API}/invitations/redeem", json={"token": token, "new_account": new_account("eve")}
    )
    assert replay.status_code == 400
    assert replay.json()["error"]["code"] == "invitation_invalid"
    assert "set-cookie" not in replay.headers


def test_signed_in_account_can_redeem_into_second_campaign(app: FastAPI, world: World) -> None:
    token = invite(app, world.campaign_b)
    alice, csrf_token = signed_in(app, "alice")
    response = alice.post(
        f"{API}/invitations/redeem", json={"token": token}, headers=csrf(csrf_token)
    )
    assert response.status_code == 201
    assert {c["id"] for c in alice.get(f"{API}/campaigns").json()} == {
        str(world.campaign_a),
        str(world.campaign_b),
    }


def test_redeem_requires_csrf_when_signed_in(app: FastAPI, world: World) -> None:
    token = invite(app, world.campaign_b)
    alice, _ = signed_in(app, "alice")
    assert alice.post(f"{API}/invitations/redeem", json={"token": token}).status_code == 403


@pytest.mark.parametrize("state", ["expired", "revoked", "unknown"])
def test_invalid_invitations_are_indistinguishable(
    app: FastAPI, world: World, db: Session, state: str
) -> None:
    token = invite(app, world.campaign_a)
    if state == "expired":
        db.execute(update(Invitation).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
    elif state == "revoked":
        db.execute(update(Invitation).values(revoked_at=datetime.now(UTC)))
    else:
        token = "x" * len(token)
    db.commit()
    response = browser(app).post(
        f"{API}/invitations/redeem", json={"token": token, "new_account": new_account("zed")}
    )
    assert response.status_code == 400
    assert response.json()["error"] == {
        "code": "invitation_invalid",
        "message": "This invitation is invalid or has expired.",
        "request_id": response.headers["x-request-id"],
    }


def test_concurrent_redemption_succeeds_exactly_once(app: FastAPI, world: World) -> None:
    token = invite(app, world.campaign_a)
    barrier = threading.Barrier(4)
    codes: list[int] = []
    lock = threading.Lock()

    def redeem(index: int) -> None:
        client = browser(app)
        barrier.wait()
        r = client.post(
            f"{API}/invitations/redeem",
            json={"token": token, "new_account": new_account(f"racer{index}")},
        )
        with lock:
            codes.append(r.status_code)

    threads = [threading.Thread(target=redeem, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(codes) == [201, 400, 400, 400]


def test_redeem_rejects_invalid_new_account_without_consuming_invitation(
    app: FastAPI, world: World
) -> None:
    token = invite(app, world.campaign_a)
    client = browser(app)
    weak = new_account("frank") | {"password": "short"}
    response = client.post(f"{API}/invitations/redeem", json={"token": token, "new_account": weak})
    assert response.status_code == 422
    assert response.json()["error"]["fields"][0]["loc"] == ["body", "new_account", "password"]
    taken = new_account("alice")
    response = client.post(f"{API}/invitations/redeem", json={"token": token, "new_account": taken})
    assert response.status_code == 409
    ok = client.post(
        f"{API}/invitations/redeem", json={"token": token, "new_account": new_account("frank")}
    )
    assert ok.status_code == 201


def test_redeem_rejects_extra_fields(app: FastAPI, world: World) -> None:
    token = invite(app, world.campaign_a)
    response = browser(app).post(
        f"{API}/invitations/redeem",
        json={"token": token, "account_id": str(world.gm), "new_account": new_account("gina")},
    )
    assert response.status_code == 422


def test_owner_and_existing_member_cannot_redeem(app: FastAPI, world: World) -> None:
    token = invite(app, world.campaign_a)
    gm, gm_csrf = signed_in(app, "gm")
    assert (
        gm.post(
            f"{API}/invitations/redeem", json={"token": token}, headers=csrf(gm_csrf)
        ).status_code
        == 409
    )
    alice, alice_csrf = signed_in(app, "alice")
    response = alice.post(
        f"{API}/invitations/redeem", json={"token": token}, headers=csrf(alice_csrf)
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "already_member"
    # Neither attempt consumed the invitation.
    ok = browser(app).post(
        f"{API}/invitations/redeem", json={"token": token, "new_account": new_account("hank")}
    )
    assert ok.status_code == 201


def test_invitation_token_stored_only_as_hash(app: FastAPI, world: World, db: Session) -> None:
    token = invite(app, world.campaign_a)
    hashes = db.scalars(select(Invitation.token_hash)).all()
    assert all(token.encode() not in h for h in hashes)


def test_invitation_expiry_is_bounded(app: FastAPI, world: World) -> None:
    gm, token = signed_in(app, "gm")
    path = f"{API}/campaigns/{world.campaign_a}/invitations"
    assert gm.post(path, json={"expires_in_hours": 721}, headers=csrf(token)).status_code == 422
    assert gm.post(path, json={"expires_in_hours": 0}, headers=csrf(token)).status_code == 422
    ok = gm.post(path, json={"expires_in_hours": 1}, headers=csrf(token))
    expires = datetime.fromisoformat(ok.json()["expires_at"])
    assert timedelta(minutes=59) < expires - datetime.now(UTC) <= timedelta(hours=1)


def test_redemption_is_throttled_per_client(app: FastAPI, world: World) -> None:
    client = browser(app)
    codes = [
        client.post(
            f"{API}/invitations/redeem", json={"token": "nope", "new_account": new_account("x")}
        ).status_code
        for _ in range(11)
    ]
    assert codes == [400] * 10 + [429]


# --- revocation ------------------------------------------------------------------------------


def test_revocation_is_effective_on_next_request(app: FastAPI, world: World, db: Session) -> None:
    alice_tab1, _ = signed_in(app, "alice")
    alice_tab2 = browser(app)
    alice_tab2.cookies.update(alice_tab1.cookies)
    a = world.campaign_a
    assert alice_tab1.get(f"{API}/campaigns/{a}/characters/{world.pc_alice}").status_code == 200

    gm, token = signed_in(app, "gm")
    revoke = gm.post(
        f"{API}/campaigns/{a}/members/{world.membership_alice}/revoke", headers=csrf(token)
    )
    assert revoke.status_code == 200
    assert revoke.json()["status"] == "revoked"

    for tab in (alice_tab1, alice_tab2):
        assert tab.get(f"{API}/campaigns/{a}").status_code == 404
        assert tab.get(f"{API}/campaigns/{a}/characters").status_code == 404
        assert tab.get(f"{API}/campaigns/{a}/characters/{world.pc_alice}").status_code == 404
        assert tab.get(f"{API}/campaigns").json() == []
        assert tab.get(f"{API}/me").status_code == 200  # account itself still valid
    statuses = db.scalars(
        select(CharacterAssignment.status).where(CharacterAssignment.account_id == world.alice)
    ).all()
    assert statuses == ["revoked"]
    # Revoking again is a no-op, not an error.
    again = gm.post(
        f"{API}/campaigns/{a}/members/{world.membership_alice}/revoke", headers=csrf(token)
    )
    assert again.status_code == 200


def test_revoked_member_cannot_rejoin_with_an_unused_invitation(app: FastAPI, world: World) -> None:
    a = world.campaign_a
    spare = invite(app, a)  # e.g. a link posted earlier in a group chat
    gm, token = signed_in(app, "gm")
    gm.post(f"{API}/campaigns/{a}/members/{world.membership_alice}/revoke", headers=csrf(token))
    alice, alice_csrf = signed_in(app, "alice")
    r = alice.post(f"{API}/invitations/redeem", json={"token": spare}, headers=csrf(alice_csrf))
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "membership_revoked"
    assert alice.get(f"{API}/campaigns/{a}").status_code == 404
    # The refused attempt did not consume the invitation.
    ok = browser(app).post(
        f"{API}/invitations/redeem", json={"token": spare, "new_account": new_account("ivy")}
    )
    assert ok.status_code == 201


def test_gm_can_reinstate_revoked_member_without_old_assignments(
    app: FastAPI, world: World
) -> None:
    gm, token = signed_in(app, "gm")
    a = world.campaign_a
    base = f"{API}/campaigns/{a}/members/{world.membership_alice}"
    gm.post(f"{base}/revoke", headers=csrf(token))
    r = gm.post(f"{base}/reinstate", headers=csrf(token))
    assert r.status_code == 200
    assert r.json()["status"] == "active"
    alice, _ = signed_in(app, "alice")
    assert alice.get(f"{API}/campaigns/{a}").status_code == 200
    assert alice.get(f"{API}/campaigns/{a}/characters").json() == []
    bob, bob_csrf = signed_in(app, "bob")
    assert bob.post(f"{base}/reinstate", headers=csrf(bob_csrf)).status_code == 403


def test_gm_can_list_and_revoke_invitations(app: FastAPI, world: World) -> None:
    a = world.campaign_a
    pending = invite(app, a)
    gm, token = signed_in(app, "gm")
    listing = gm.get(f"{API}/campaigns/{a}/invitations").json()
    statuses = sorted(i["status"] for i in listing)
    assert statuses == ["pending", "redeemed", "redeemed"]  # Alice, Bob, and the new one
    assert all("token" not in i for i in listing)
    assert pending not in str(listing)
    pending_id = next(i["id"] for i in listing if i["status"] == "pending")
    r = gm.post(f"{API}/campaigns/{a}/invitations/{pending_id}/revoke", headers=csrf(token))
    assert r.status_code == 200
    assert r.json()["status"] == "revoked"
    redeem = browser(app).post(
        f"{API}/invitations/redeem", json={"token": pending, "new_account": new_account("jo")}
    )
    assert redeem.json()["error"]["code"] == "invitation_invalid"


def test_invitation_management_is_gm_only_and_campaign_scoped(app: FastAPI, world: World) -> None:
    invite(app, world.campaign_b)
    gm, token = signed_in(app, "gm")
    b_invitation = gm.get(f"{API}/campaigns/{world.campaign_b}/invitations").json()[-1]["id"]
    wrong_path = f"{API}/campaigns/{world.campaign_a}/invitations/{b_invitation}/revoke"
    assert gm.post(wrong_path, headers=csrf(token)).status_code == 404
    alice, _ = signed_in(app, "alice")
    assert alice.get(f"{API}/campaigns/{world.campaign_a}/invitations").status_code == 403
    oscar, _ = signed_in(app, "oscar")
    assert oscar.get(f"{API}/campaigns/{world.campaign_a}/invitations").status_code == 404


def test_revoke_membership_of_other_campaign_via_wrong_path_is_404(
    app: FastAPI, world: World, db: Session
) -> None:
    gm, token = signed_in(app, "gm")
    path = f"{API}/campaigns/{world.campaign_a}/members/{world.membership_carol}/revoke"
    assert gm.post(path, headers=csrf(token)).status_code == 404
    assert db.get(Membership, world.membership_carol).status == "active"  # type: ignore[union-attr]


def test_gm_member_list_is_campaign_scoped(app: FastAPI, world: World) -> None:
    gm, _ = signed_in(app, "gm")
    members = gm.get(f"{API}/campaigns/{world.campaign_a}/members").json()
    assert {m["display_name"] for m in members} == {"Alice", "Bob"}
    assert set(members[0]) == {"membership_id", "account_id", "display_name", "status"}


# --- leak sweep --------------------------------------------------------------------------------


def test_no_gm_private_text_reaches_any_non_gm_response(app: FastAPI, world: World) -> None:
    campaigns = (world.campaign_a, world.campaign_b, world.campaign_z)
    characters = (world.pc_alice, world.pc_bob, world.pc_carol, world.pc_z, world.npc_a)
    paths = [f"{API}/campaigns", f"{API}/me"]
    for c in campaigns:
        paths += [
            f"{API}/campaigns/{c}",
            f"{API}/campaigns/{c}/members",
            f"{API}/campaigns/{c}/characters",
        ]
        paths += [f"{API}/campaigns/{c}/characters/{ch}" for ch in characters]
    for name in ("alice", "bob", "carol", "oscar"):
        client, _ = signed_in(app, name)
        for path in paths:
            response = client.get(path)
            assert SECRET_MARKER not in response.text, (name, path)
            assert "gm_notes" not in response.text, (name, path)


# --- CSRF coverage ----------------------------------------------------------------------------


PUBLIC_UNSAFE_ROUTES = {f"{API}/auth/login"}


def _dependency_calls(dependant: object) -> set[object]:
    calls: set[object] = set()
    stack = [dependant]
    while stack:
        current = stack.pop()
        calls.add(getattr(current, "call", None))
        stack.extend(getattr(current, "dependencies", []))
    return calls


def test_every_unsafe_route_is_session_checked_or_explicitly_public(app: FastAPI) -> None:
    unsafe: list[tuple[str | None, APIRoute]] = [
        (ctx.path, ctx.route)
        for ctx in iter_route_contexts(app.routes)
        if isinstance(ctx.route, APIRoute)
        and (ctx.methods or set()) & {"POST", "PUT", "PATCH", "DELETE"}
    ]
    assert len(unsafe) >= 8  # guards against the inventory silently finding nothing
    for path, route in unsafe:
        if path in PUBLIC_UNSAFE_ROUTES:
            continue
        assert get_optional_actor in _dependency_calls(route.dependant), path
