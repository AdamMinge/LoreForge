"""P0-03 T3: player read paths over publication snapshots (SEC-03/04/05/08).

Every player read path (feed, get, search, related) is filtered by the same
audience predicate in SQL, so counts, search hits and ETags never reflect rows
the caller cannot see.
"""

import uuid
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.helpers import csrf, signed_in
from tests.world import SECRET_MARKER, World

API = "/api/v1"


@dataclass(frozen=True)
class Published:
    entry_all: str  # source IDs (must never reach players)
    entry_alice: str
    entry_draft: str
    pub_all: str  # publication IDs
    pub_alice: str
    pub_b: str


def _post(client: TestClient, token: str, path: str, body: dict[str, Any]) -> dict[str, Any]:
    r = client.post(f"{API}{path}", json=body, headers=csrf(token))
    assert r.status_code in (200, 201), r.text
    out: dict[str, Any] = r.json()
    return out


@pytest.fixture
def published(app: FastAPI, world: World) -> Published:
    gm, token = signed_in(app, "gm")
    a, b = world.campaign_a, world.campaign_b

    def entry(campaign: uuid.UUID, title: str, summary: str, body: str) -> str:
        secret = f"{SECRET_MARKER} vampire lair under {title}"
        created = _post(
            gm,
            token,
            f"/campaigns/{campaign}/lore",
            {"title": title, "summary": summary, "body": body, "gm_secret": secret},
        )
        return str(created["id"])

    e_all = entry(a, "Tavern Rumour", "Ale is cheap tonight", "unpublished-body-words")
    e_alice = entry(a, "Letter for Alice", "A sealed letter", "Meet me at the bridge")
    e_draft = entry(a, "Unpublished Ruin", "draft summary", "draft body")
    e_b = entry(b, "Carol Map", "Map of the coast", "")
    relations = (
        (e_all, e_alice, "mentions", True),
        (e_all, e_draft, "leads to", True),  # visible label, unpublished endpoint
        (e_alice, e_all, "hidden-link", False),  # GM-only relation
    )
    for src, dst, label, visible in relations:
        _post(
            gm,
            token,
            f"/campaigns/{a}/lore/relations",
            {"from_entry_id": src, "to_entry_id": dst, "label": label, "player_visible": visible},
        )
    pub_all = _post(
        gm,
        token,
        f"/campaigns/{a}/publications",
        {
            "source_id": e_all,
            "expected_source_revision": 1,
            "fields": ["summary"],
            "audience": "all_players",
        },
    )
    pub_alice = _post(
        gm,
        token,
        f"/campaigns/{a}/publications",
        {
            "source_id": e_alice,
            "expected_source_revision": 1,
            "fields": ["summary", "body"],
            "audience": "selected",
            "membership_ids": [str(world.membership_alice)],
        },
    )
    pub_b = _post(
        gm,
        token,
        f"/campaigns/{b}/publications",
        {
            "source_id": e_b,
            "expected_source_revision": 1,
            "fields": ["summary"],
            "audience": "all_players",
        },
    )
    return Published(e_all, e_alice, e_draft, pub_all["id"], pub_alice["id"], pub_b["id"])


def feed_titles(client: TestClient, campaign: uuid.UUID) -> list[str]:
    r = client.get(f"{API}/campaigns/{campaign}/feed")
    assert r.status_code == 200, r.text
    return sorted(h["title"] for h in r.json()["handouts"])


def without_request_id(body: dict[str, Any]) -> dict[str, Any]:
    error = dict(body["error"])
    error.pop("request_id")
    return error


# --- visibility per audience ----------------------------------------------------------------


def test_feed_shows_each_player_only_their_audience(
    app: FastAPI, world: World, published: Published
) -> None:
    alice, _ = signed_in(app, "alice")
    bob, _ = signed_in(app, "bob")
    carol, _ = signed_in(app, "carol")
    oscar, _ = signed_in(app, "oscar")
    assert feed_titles(alice, world.campaign_a) == ["Letter for Alice", "Tavern Rumour"]
    assert feed_titles(bob, world.campaign_a) == ["Tavern Rumour"]
    assert feed_titles(carol, world.campaign_b) == ["Carol Map"]
    assert carol.get(f"{API}/campaigns/{world.campaign_a}/feed").status_code == 404
    assert oscar.get(f"{API}/campaigns/{world.campaign_a}/feed").status_code == 404


def test_handout_projection_has_only_published_fields(
    app: FastAPI, world: World, published: Published
) -> None:
    alice, _ = signed_in(app, "alice")
    r = alice.get(f"{API}/campaigns/{world.campaign_a}/handouts/{published.pub_all}")
    assert r.status_code == 200
    handout = r.json()
    assert set(handout) == {
        "id",
        "title",
        "summary",
        "body",
        "has_asset",
        "published_at",
    }  # no revision: audience-only changes must not be observable
    assert (handout["summary"], handout["body"]) == ("Ale is cheap tonight", None)
    assert published.entry_all not in r.text


def test_targeted_handout_is_indistinguishable_from_missing_for_others(
    app: FastAPI, world: World, published: Published
) -> None:
    missing = uuid.uuid4()
    a = world.campaign_a
    bob, _ = signed_in(app, "bob")
    hidden = bob.get(f"{API}/campaigns/{a}/handouts/{published.pub_alice}")
    absent = bob.get(f"{API}/campaigns/{a}/handouts/{missing}")
    assert hidden.status_code == absent.status_code == 404
    assert without_request_id(hidden.json()) == without_request_id(absent.json())
    # Other campaign's publication through own campaign path, and source IDs: also 404.
    for pid in (published.pub_b, published.entry_alice, published.entry_draft):
        assert bob.get(f"{API}/campaigns/{a}/handouts/{pid}").status_code == 404


def test_malformed_handout_id_gets_fixed_error_without_echo(
    app: FastAPI, world: World, published: Published
) -> None:
    alice, _ = signed_in(app, "alice")
    r = alice.get(f"{API}/campaigns/{world.campaign_a}/handouts/<script>x</script>")
    assert r.status_code in (404, 422)
    assert "script" not in r.text


# --- search -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "query", "expected"),
    [
        ("alice", "bridge", ["Letter for Alice"]),
        ("bob", "bridge", []),  # targeted to Alice only
        ("alice", "ale", ["Tavern Rumour"]),
        ("alice", "vampire", []),  # GM secret text is never in any snapshot
        ("alice", SECRET_MARKER, []),
        ("alice", "unpublished-body-words", []),  # field not selected for publication
        ("alice", "draft", []),  # source never published
        ("carol", "coast", ["Carol Map"]),
    ],
)
def test_search_matches_only_visible_snapshot_text(
    app: FastAPI, world: World, published: Published, name: str, query: str, expected: list[str]
) -> None:
    client, _ = signed_in(app, name)
    campaign = world.campaign_b if name == "carol" else world.campaign_a
    r = client.get(f"{API}/campaigns/{campaign}/handouts/search", params={"q": query})
    assert r.status_code == 200, r.text
    assert sorted(h["title"] for h in r.json()) == expected


def test_search_in_foreign_campaign_is_404(
    app: FastAPI, world: World, published: Published
) -> None:
    carol, _ = signed_in(app, "carol")
    r = carol.get(f"{API}/campaigns/{world.campaign_a}/handouts/search", params={"q": "ale"})
    assert r.status_code == 404


# --- relations ----------------------------------------------------------------------------------


def test_related_links_require_visible_relation_and_both_ends_visible(
    app: FastAPI, world: World, published: Published
) -> None:
    a = world.campaign_a
    alice, _ = signed_in(app, "alice")
    bob, _ = signed_in(app, "bob")
    r = alice.get(f"{API}/campaigns/{a}/handouts/{published.pub_all}/related")
    assert r.status_code == 200, r.text
    assert r.json() == [
        {
            "label": "mentions",
            "direction": "outgoing",
            "handout_id": published.pub_alice,
            "title": "Letter for Alice",
        }
    ]
    back = alice.get(f"{API}/campaigns/{a}/handouts/{published.pub_alice}/related").json()
    assert [link["label"] for link in back] == ["mentions"]  # hidden-link never shown
    assert bob.get(f"{API}/campaigns/{a}/handouts/{published.pub_all}/related").json() == []
    hidden = bob.get(f"{API}/campaigns/{a}/handouts/{published.pub_alice}/related")
    assert hidden.status_code == 404


# --- refresh / ETag ----------------------------------------------------------------------------


def test_feed_supports_conditional_requests_and_is_not_cached(
    app: FastAPI, world: World, published: Published
) -> None:
    alice, _ = signed_in(app, "alice")
    path = f"{API}/campaigns/{world.campaign_a}/feed"
    first = alice.get(path)
    etag = first.headers["ETag"]
    assert first.headers["Cache-Control"] == "no-store"
    again = alice.get(path, headers={"If-None-Match": etag})
    assert again.status_code == 304
    assert again.content == b""
    assert again.headers["ETag"] == etag


def test_feed_etag_does_not_change_for_updates_the_player_cannot_see(
    app: FastAPI, world: World, published: Published
) -> None:
    a = world.campaign_a
    bob, _ = signed_in(app, "bob")
    alice, _ = signed_in(app, "alice")
    bob_etag = bob.get(f"{API}/campaigns/{a}/feed").headers["ETag"]
    alice_etag = alice.get(f"{API}/campaigns/{a}/feed").headers["ETag"]

    gm, token = signed_in(app, "gm")
    _post(
        gm,
        token,
        f"/campaigns/{a}/publications/{published.pub_alice}/republish",
        {
            "expected_revision": 1,
            "expected_source_revision": 1,
            "fields": ["summary"],
            "audience": "selected",
            "membership_ids": [str(world.membership_alice)],
        },
    )
    # A private source edit of a handout Bob *can* see changes nothing visible either.
    edit = gm.patch(
        f"{API}/campaigns/{a}/lore/{published.entry_all}",
        json={"expected_revision": 1, "summary": f"{SECRET_MARKER} edited"},
        headers=csrf(token),
    )
    assert edit.status_code == 200
    unchanged = bob.get(f"{API}/campaigns/{a}/feed", headers={"If-None-Match": bob_etag})
    assert unchanged.status_code == 304
    changed = alice.get(f"{API}/campaigns/{a}/feed", headers={"If-None-Match": alice_etag})
    assert changed.status_code == 200
    assert SECRET_MARKER not in changed.text


def test_co_recipient_cannot_observe_audience_changes(
    app: FastAPI, world: World, published: Published
) -> None:
    """Who else can see a handout is GM-private: Alice's view and ETag must not change
    when Bob is added to (or, by revocation, removed from) her handout's audience."""
    a = world.campaign_a
    alice, _ = signed_in(app, "alice")
    path = f"{API}/campaigns/{a}/feed"
    first = alice.get(path)
    etag = first.headers["ETag"]
    gm, token = signed_in(app, "gm")
    _post(
        gm,
        token,
        f"/campaigns/{a}/publications/{published.pub_alice}/audience",
        {
            "expected_revision": 1,
            "audience": "selected",
            "membership_ids": [str(world.membership_alice), str(world.membership_bob)],
        },
    )
    assert alice.get(path, headers={"If-None-Match": etag}).status_code == 304
    gm.post(f"{API}/campaigns/{a}/members/{world.membership_bob}/revoke", headers=csrf(token))
    assert alice.get(path, headers={"If-None-Match": etag}).status_code == 304
    single = alice.get(f"{API}/campaigns/{a}/handouts/{published.pub_alice}").json()
    assert single == next(h for h in first.json()["handouts"] if h["id"] == published.pub_alice)


def test_explicit_gm_operations_change_what_players_see_next(
    app: FastAPI, world: World, published: Published
) -> None:
    a = world.campaign_a
    gm, token = signed_in(app, "gm")
    alice, _ = signed_in(app, "alice")
    bob, _ = signed_in(app, "bob")
    _post(
        gm,
        token,
        f"/campaigns/{a}/publications/{published.pub_alice}/audience",
        {"expected_revision": 1, "audience": "all_players", "membership_ids": []},
    )
    assert "Letter for Alice" in feed_titles(bob, a)
    _post(
        gm,
        token,
        f"/campaigns/{a}/publications/{published.pub_alice}/unpublish",
        {"expected_revision": 2},
    )
    assert "Letter for Alice" not in feed_titles(alice, a)
    assert alice.get(f"{API}/campaigns/{a}/handouts/{published.pub_alice}").status_code == 404
    r = alice.get(f"{API}/campaigns/{a}/handouts/search", params={"q": "bridge"})
    assert r.json() == []


def test_revoked_member_gets_404_on_every_player_read(
    app: FastAPI, world: World, published: Published
) -> None:
    a = world.campaign_a
    alice, _ = signed_in(app, "alice")
    assert alice.get(f"{API}/campaigns/{a}/feed").status_code == 200
    gm, token = signed_in(app, "gm")
    gm.post(f"{API}/campaigns/{a}/members/{world.membership_alice}/revoke", headers=csrf(token))
    for path in (
        f"/campaigns/{a}/feed",
        f"/campaigns/{a}/handouts/{published.pub_all}",
        f"/campaigns/{a}/handouts/{published.pub_all}/related",
        f"/campaigns/{a}/handouts/search?q=ale",
        f"/campaigns/{a}/handouts/{published.pub_all}/asset",
    ):
        assert alice.get(f"{API}{path}").status_code == 404, path


def test_gm_sees_every_published_handout_in_the_feed(
    app: FastAPI, world: World, published: Published
) -> None:
    gm, _ = signed_in(app, "gm")
    assert feed_titles(gm, world.campaign_a) == ["Letter for Alice", "Tavern Rumour"]


# --- leak sweep ---------------------------------------------------------------------------------


def test_no_private_or_unaddressed_content_reaches_any_player_read(
    app: FastAPI, world: World, published: Published
) -> None:
    a, b = world.campaign_a, world.campaign_b
    ids = [
        published.pub_all,
        published.pub_alice,
        published.pub_b,
        published.entry_all,
        published.entry_alice,
        published.entry_draft,
        str(uuid.uuid4()),
    ]
    paths = [f"/campaigns/{c}/feed" for c in (a, b)]
    for c in (a, b):
        paths += [f"/campaigns/{c}/handouts/{i}" for i in ids]
        paths += [f"/campaigns/{c}/handouts/{i}/related" for i in ids]
        paths += [f"/campaigns/{c}/handouts/{i}/asset" for i in ids]
        paths += [
            f"/campaigns/{c}/handouts/search?q={q}"
            for q in ("vampire", "lair", "draft", "bridge", "hidden", "Ruin")
        ]
    forbidden_everywhere = [
        SECRET_MARKER,
        "vampire",
        "gm_secret",
        "Unpublished Ruin",
        "hidden-link",
        "unpublished-body-words",
        published.entry_all,
        published.entry_alice,
        published.entry_draft,
    ]
    for name in ("alice", "bob", "carol", "oscar"):
        client, _ = signed_in(app, name)
        for path in paths:
            r = client.get(f"{API}{path}")
            assert r.headers["Cache-Control"] == "no-store", path
            for needle in forbidden_everywhere:
                assert needle not in r.text, (name, path, needle)
            if name != "alice":
                assert "Letter for Alice" not in r.text, (name, path)
                assert "bridge" not in r.text, (name, path)
