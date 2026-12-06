"""P0-03 T2: GM lore authoring and publication management (preview, publish,
republish, audience change, unpublish). Player read paths are tested in
test_publication_player.py."""

import uuid
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from loreforge_api.audit import AuditEvent
from loreforge_api.publication.models import Publication, PublicationAudience
from tests.helpers import csrf, signed_in
from tests.world import SECRET_MARKER, World

API = "/api/v1"


def gm(app: FastAPI) -> tuple[TestClient, dict[str, str]]:
    client, token = signed_in(app, "gm")
    return client, csrf(token)


def create_entry(app: FastAPI, campaign_id: uuid.UUID, **overrides: str) -> dict[str, Any]:
    client, headers = gm(app)
    body = {
        "title": "Old Mill",
        "summary": "A ruined mill by the river.",
        "body": "Locals avoid it after dark.",
        "gm_secret": f"{SECRET_MARKER}: the miller is a vampire",
    } | overrides
    r = client.post(f"{API}/campaigns/{campaign_id}/lore", json=body, headers=headers)
    assert r.status_code == 201, r.text
    entry: dict[str, Any] = r.json()
    return entry


def publish_body(entry_id: str, **overrides: object) -> dict[str, object]:
    return {
        "source_id": entry_id,
        "expected_source_revision": 1,
        "fields": ["summary"],
        "audience": "all_players",
    } | overrides


# --- lore entries (GM-only authoring) -----------------------------------------------------------


def test_gm_creates_reads_and_updates_lore_with_expected_revision(
    app: FastAPI, world: World
) -> None:
    client, headers = gm(app)
    entry = create_entry(app, world.campaign_a)
    assert entry["revision"] == 1
    assert entry["gm_secret"].startswith(SECRET_MARKER)
    base = f"{API}/campaigns/{world.campaign_a}/lore"
    assert [e["id"] for e in client.get(base).json()] == [entry["id"]]

    r = client.patch(
        f"{base}/{entry['id']}", json={"expected_revision": 1, "body": "New body"}, headers=headers
    )
    assert r.status_code == 200, r.text
    assert (r.json()["revision"], r.json()["body"]) == (2, "New body")

    stale = client.patch(
        f"{base}/{entry['id']}", json={"expected_revision": 1, "title": "X"}, headers=headers
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "revision_conflict"
    assert client.get(f"{base}/{entry['id']}").json()["title"] == "Old Mill"


def test_lore_update_requires_at_least_one_field(app: FastAPI, world: World) -> None:
    client, headers = gm(app)
    entry = create_entry(app, world.campaign_a)
    path = f"{API}/campaigns/{world.campaign_a}/lore/{entry['id']}"
    assert client.patch(path, json={"expected_revision": 1}, headers=headers).status_code == 422


def test_lore_of_another_campaign_is_not_reachable(app: FastAPI, world: World) -> None:
    client, headers = gm(app)
    entry_b = create_entry(app, world.campaign_b)
    path = f"{API}/campaigns/{world.campaign_a}/lore/{entry_b['id']}"
    assert client.get(path).status_code == 404
    assert (
        client.patch(path, json={"expected_revision": 1, "title": "X"}, headers=headers).status_code
        == 404
    )


def test_relations_stay_inside_one_campaign(app: FastAPI, world: World) -> None:
    client, headers = gm(app)
    a1 = create_entry(app, world.campaign_a, title="Mill")
    a2 = create_entry(app, world.campaign_a, title="River")
    b1 = create_entry(app, world.campaign_b, title="Elsewhere")
    base = f"{API}/campaigns/{world.campaign_a}/lore/relations"
    ok = client.post(
        base,
        json={"from_entry_id": a1["id"], "to_entry_id": a2["id"], "label": "next to"},
        headers=headers,
    )
    assert ok.status_code == 201, ok.text
    assert ok.json()["player_visible"] is False  # hidden by default
    cross = client.post(
        base,
        json={"from_entry_id": a1["id"], "to_entry_id": b1["id"], "label": "x"},
        headers=headers,
    )
    assert cross.status_code == 404
    self_link = client.post(
        base,
        json={"from_entry_id": a1["id"], "to_entry_id": a1["id"], "label": "x"},
        headers=headers,
    )
    assert self_link.status_code == 422
    assert [r["label"] for r in client.get(base).json()] == ["next to"]


# --- preview / publish ------------------------------------------------------------------------


def test_preview_is_exactly_the_stored_player_view_and_persists_nothing(
    app: FastAPI, world: World, db: Session
) -> None:
    client, headers = gm(app)
    entry = create_entry(app, world.campaign_a)
    base = f"{API}/campaigns/{world.campaign_a}/publications"
    body = publish_body(entry["id"], fields=["summary", "body"])
    preview = client.post(f"{base}/preview", json=body, headers=headers)
    assert preview.status_code == 200, preview.text
    assert preview.json() == {
        "source_revision": 1,
        "player_view": {
            "title": "Old Mill",
            "summary": "A ruined mill by the river.",
            "body": "Locals avoid it after dark.",
            "has_asset": False,
        },
    }
    assert db.scalar(select(Publication.id)) is None

    published = client.post(base, json=body, headers=headers)
    assert published.status_code == 201, published.text
    assert published.json()["player_view"] == preview.json()["player_view"]
    assert SECRET_MARKER not in str(published.json()["player_view"])


def test_unselected_fields_are_not_in_the_snapshot(app: FastAPI, world: World, db: Session) -> None:
    client, headers = gm(app)
    entry = create_entry(app, world.campaign_a)
    r = client.post(
        f"{API}/campaigns/{world.campaign_a}/publications",
        json=publish_body(entry["id"], fields=[]),
        headers=headers,
    )
    assert r.json()["player_view"] == {
        "title": "Old Mill",
        "summary": None,
        "body": None,
        "has_asset": False,
    }
    row = db.scalars(select(Publication)).one()
    assert row.snapshot == {"title": "Old Mill"}
    assert "ruined" not in row.search_text


@pytest.mark.parametrize("field", ["gm_secret", "title", "anything"])
def test_only_summary_and_body_are_selectable(app: FastAPI, world: World, field: str) -> None:
    client, headers = gm(app)
    entry = create_entry(app, world.campaign_a)
    for suffix in ("/preview", ""):
        r = client.post(
            f"{API}/campaigns/{world.campaign_a}/publications{suffix}",
            json=publish_body(entry["id"], fields=[field]),
            headers=headers,
        )
        assert r.status_code == 422, (field, suffix)
        assert SECRET_MARKER not in r.text


def test_gm_secret_never_reaches_snapshot_or_search_text(
    app: FastAPI, world: World, db: Session
) -> None:
    """The secret field itself is never copied; whatever the GM types into a
    publishable field is the GM's explicit choice and is published as previewed."""
    client, headers = gm(app)
    entry = create_entry(app, world.campaign_a)
    client.post(
        f"{API}/campaigns/{world.campaign_a}/publications",
        json=publish_body(entry["id"], fields=["summary", "body"]),
        headers=headers,
    )
    row = db.scalars(select(Publication)).one()
    assert SECRET_MARKER not in str(row.snapshot)
    assert SECRET_MARKER not in row.search_text


def test_selected_audience_must_be_active_members_of_this_campaign(
    app: FastAPI, world: World
) -> None:
    client, headers = gm(app)
    entry = create_entry(app, world.campaign_a)
    base = f"{API}/campaigns/{world.campaign_a}/publications"
    cases: list[dict[str, object]] = [
        {"audience": "selected", "membership_ids": []},
        {"audience": "selected", "membership_ids": [str(world.membership_carol)]},  # campaign B
        {"audience": "selected", "membership_ids": [str(uuid.uuid4())]},
        {"audience": "all_players", "membership_ids": [str(world.membership_alice)]},
    ]
    for case in cases:
        r = client.post(base, json=publish_body(entry["id"], **case), headers=headers)
        assert r.status_code == 422, case
        assert r.json()["error"]["code"] == "invalid_audience", case

    client.post(
        f"{API}/campaigns/{world.campaign_a}/members/{world.membership_bob}/revoke", headers=headers
    )
    revoked = client.post(
        base,
        json=publish_body(
            entry["id"], audience="selected", membership_ids=[str(world.membership_bob)]
        ),
        headers=headers,
    )
    assert revoked.status_code == 422

    ok = client.post(
        base,
        json=publish_body(
            entry["id"], audience="selected", membership_ids=[str(world.membership_alice)]
        ),
        headers=headers,
    )
    assert ok.status_code == 201, ok.text
    assert ok.json()["membership_ids"] == [str(world.membership_alice)]


def test_source_from_another_campaign_cannot_be_published(app: FastAPI, world: World) -> None:
    client, headers = gm(app)
    entry_b = create_entry(app, world.campaign_b)
    r = client.post(
        f"{API}/campaigns/{world.campaign_a}/publications",
        json=publish_body(entry_b["id"]),
        headers=headers,
    )
    assert r.status_code == 404


def test_publish_refuses_a_source_changed_since_the_preview(
    app: FastAPI, world: World, db: Session
) -> None:
    """07-ux: the GM confirms exactly what was previewed; a concurrent edit is a conflict."""
    client, headers = gm(app)
    entry = create_entry(app, world.campaign_a)
    base = f"{API}/campaigns/{world.campaign_a}/publications"
    body = publish_body(entry["id"])
    assert client.post(f"{base}/preview", json=body, headers=headers).status_code == 200
    client.patch(  # e.g. another tab
        f"{API}/campaigns/{world.campaign_a}/lore/{entry['id']}",
        json={"expected_revision": 1, "summary": f"{SECRET_MARKER} pasted by mistake"},
        headers=headers,
    )
    for suffix in ("", "/preview"):
        r = client.post(f"{base}{suffix}", json=body, headers=headers)
        assert r.status_code == 409, suffix
        assert r.json()["error"]["code"] == "source_changed"
        assert SECRET_MARKER not in r.text
    assert db.scalar(select(Publication.id)) is None


# --- snapshot semantics -------------------------------------------------------------------------


def test_source_edits_do_not_change_snapshot_but_mark_it_stale(app: FastAPI, world: World) -> None:
    client, headers = gm(app)
    entry = create_entry(app, world.campaign_a)
    base = f"{API}/campaigns/{world.campaign_a}/publications"
    pub = client.post(base, json=publish_body(entry["id"]), headers=headers).json()
    assert pub["stale"] is False

    client.patch(
        f"{API}/campaigns/{world.campaign_a}/lore/{entry['id']}",
        json={"expected_revision": 1, "summary": f"{SECRET_MARKER} rewritten summary"},
        headers=headers,
    )
    after = client.get(f"{base}/{pub['id']}").json()
    assert after["stale"] is True
    assert after["player_view"] == pub["player_view"]
    assert after["source_revision"] == 1


def test_republish_replaces_snapshot_with_current_source(app: FastAPI, world: World) -> None:
    client, headers = gm(app)
    entry = create_entry(app, world.campaign_a)
    base = f"{API}/campaigns/{world.campaign_a}/publications"
    pub = client.post(base, json=publish_body(entry["id"]), headers=headers).json()
    client.patch(
        f"{API}/campaigns/{world.campaign_a}/lore/{entry['id']}",
        json={"expected_revision": 1, "summary": "Updated summary"},
        headers=headers,
    )
    r = client.post(
        f"{base}/{pub['id']}/republish",
        json={
            "expected_revision": 1,
            "expected_source_revision": 2,
            "fields": ["summary"],
            "audience": "all_players",
        },
        headers=headers,
    )
    assert r.status_code == 200, r.text
    out = r.json()
    assert (out["revision"], out["source_revision"], out["stale"]) == (2, 2, False)
    assert out["player_view"]["summary"] == "Updated summary"

    conflict = client.post(
        f"{base}/{pub['id']}/republish",
        json={
            "expected_revision": 1,
            "expected_source_revision": 2,
            "fields": [],
            "audience": "all_players",
        },
        headers=headers,
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "revision_conflict"


def test_audience_change_keeps_snapshot(app: FastAPI, world: World, db: Session) -> None:
    client, headers = gm(app)
    entry = create_entry(app, world.campaign_a)
    base = f"{API}/campaigns/{world.campaign_a}/publications"
    pub = client.post(base, json=publish_body(entry["id"]), headers=headers).json()
    r = client.post(
        f"{base}/{pub['id']}/audience",
        json={
            "expected_revision": 1,
            "audience": "selected",
            "membership_ids": [str(world.membership_bob)],
        },
        headers=headers,
    )
    assert r.status_code == 200, r.text
    assert (r.json()["audience"], r.json()["revision"]) == ("selected", 2)
    assert r.json()["player_view"] == pub["player_view"]
    assert db.scalars(select(PublicationAudience.membership_id)).all() == [world.membership_bob]


def test_unpublish_marks_unpublished_and_is_idempotent(app: FastAPI, world: World) -> None:
    client, headers = gm(app)
    entry = create_entry(app, world.campaign_a)
    base = f"{API}/campaigns/{world.campaign_a}/publications"
    pub = client.post(base, json=publish_body(entry["id"]), headers=headers).json()
    r = client.post(f"{base}/{pub['id']}/unpublish", json={"expected_revision": 1}, headers=headers)
    assert r.status_code == 200, r.text
    assert (r.json()["status"], r.json()["revision"]) == ("unpublished", 2)
    again = client.post(
        f"{base}/{pub['id']}/unpublish", json={"expected_revision": 2}, headers=headers
    )
    assert (again.status_code, again.json()["revision"]) == (200, 2)


def test_revoking_a_member_removes_them_from_targeted_audiences(
    app: FastAPI, world: World, db: Session
) -> None:
    client, headers = gm(app)
    entry = create_entry(app, world.campaign_a)
    base = f"{API}/campaigns/{world.campaign_a}/publications"
    pub = client.post(
        base,
        json=publish_body(
            entry["id"],
            audience="selected",
            membership_ids=[str(world.membership_alice), str(world.membership_bob)],
        ),
        headers=headers,
    ).json()
    client.post(
        f"{API}/campaigns/{world.campaign_a}/members/{world.membership_alice}/revoke",
        headers=headers,
    )
    after = client.get(f"{base}/{pub['id']}").json()
    assert after["membership_ids"] == [str(world.membership_bob)]
    assert after["revision"] == 2  # visible change to the GM's expected-revision checks
    client.post(
        f"{API}/campaigns/{world.campaign_a}/members/{world.membership_alice}/reinstate",
        headers=headers,
    )
    assert db.scalars(select(PublicationAudience.membership_id)).all() == [world.membership_bob]


def test_publication_writes_are_audited_without_content(
    app: FastAPI, world: World, db: Session
) -> None:
    client, headers = gm(app)
    entry = create_entry(app, world.campaign_a)
    base = f"{API}/campaigns/{world.campaign_a}/publications"
    pub = client.post(base, json=publish_body(entry["id"]), headers=headers).json()
    client.post(
        f"{base}/{pub['id']}/audience",
        json={"expected_revision": 1, "audience": "all_players", "membership_ids": []},
        headers=headers,
    )
    client.post(f"{base}/{pub['id']}/unpublish", json={"expected_revision": 2}, headers=headers)
    events = db.scalars(select(AuditEvent).where(AuditEvent.campaign_id == world.campaign_a)).all()
    actions = [e.action for e in events]
    for action in (
        "lore_entry.created",
        "publication.published",
        "publication.audience_changed",
        "publication.unpublished",
    ):
        assert action in actions
    dumped = " ".join(f"{e.details}" for e in events)
    assert "Old Mill" not in dumped
    assert SECRET_MARKER not in dumped


# --- authorization -------------------------------------------------------------------------------


def _gm_routes(world: World, entry_id: str, pub_id: str) -> list[tuple[str, str, object]]:
    a = world.campaign_a
    return [
        ("GET", f"{API}/campaigns/{a}/lore", None),
        ("POST", f"{API}/campaigns/{a}/lore", {"title": "x"}),
        ("GET", f"{API}/campaigns/{a}/lore/{entry_id}", None),
        ("PATCH", f"{API}/campaigns/{a}/lore/{entry_id}", {"expected_revision": 1, "title": "x"}),
        ("GET", f"{API}/campaigns/{a}/lore/relations", None),
        (
            "POST",
            f"{API}/campaigns/{a}/lore/relations",
            {"from_entry_id": entry_id, "to_entry_id": entry_id, "label": "x"},
        ),
        ("GET", f"{API}/campaigns/{a}/publications", None),
        ("GET", f"{API}/campaigns/{a}/publications/{pub_id}", None),
        ("POST", f"{API}/campaigns/{a}/publications/preview", publish_body(entry_id)),
        ("POST", f"{API}/campaigns/{a}/publications", publish_body(entry_id)),
        (
            "POST",
            f"{API}/campaigns/{a}/publications/{pub_id}/republish",
            {
                "expected_revision": 1,
                "expected_source_revision": 1,
                "fields": [],
                "audience": "all_players",
            },
        ),
        (
            "POST",
            f"{API}/campaigns/{a}/publications/{pub_id}/audience",
            {"expected_revision": 1, "audience": "all_players", "membership_ids": []},
        ),
        ("POST", f"{API}/campaigns/{a}/publications/{pub_id}/unpublish", {"expected_revision": 1}),
    ]


@pytest.mark.parametrize(("name", "expected"), [("alice", 403), ("oscar", 404), ("carol", 404)])
def test_non_gm_cannot_use_any_gm_lore_or_publication_route(
    app: FastAPI, world: World, db: Session, name: str, expected: int
) -> None:
    client, headers = gm(app)
    entry = create_entry(app, world.campaign_a)
    pub = client.post(
        f"{API}/campaigns/{world.campaign_a}/publications",
        json=publish_body(entry["id"]),
        headers=headers,
    ).json()
    audit_before = len(db.scalars(select(AuditEvent.id)).all())

    other, token = signed_in(app, name)
    for method, path, body in _gm_routes(world, entry["id"], pub["id"]):
        r = other.request(method, path, json=body, headers=csrf(token))
        assert r.status_code == expected, (method, path, r.text)
        assert SECRET_MARKER not in r.text
        assert "Old Mill" not in r.text

    db.expire_all()
    # Only the non-GM's own login was audited; nothing else changed.
    assert len(db.scalars(select(AuditEvent.id)).all()) == audit_before + 1
    assert db.scalars(select(Publication.revision)).all() == [1]
