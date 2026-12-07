"""P0-06 T2: persisted GM-only extraction jobs with scoped retrieval (AI-01, AI-03)."""

import json
import re
import uuid
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from loreforge_api.ai.gateway import (
    MockProvider,
    NoProvider,
    ProviderFailed,
    ProviderUnavailable,
)
from loreforge_api.ai.models import AiJob
from loreforge_api.ai.prompting import Prompt
from loreforge_api.config import Settings
from loreforge_api.lore.models import LoreEntry
from loreforge_api.publication.models import Publication
from tests.helpers import csrf, signed_in
from tests.world import SECRET_MARKER, World

API = "/api/v1"
NOTES = "Mira paid the ferryman Oskar five gold coins. Oskar vanished into the fog."


def lore(app: FastAPI, campaign: uuid.UUID, title: str, body: str = "") -> str:
    gm, token = signed_in(app, "gm")
    r = gm.post(
        f"{API}/campaigns/{campaign}/lore",
        json={"title": title, "body": body, "gm_secret": f"{SECRET_MARKER} {title}"},
        headers=csrf(token),
    )
    assert r.status_code == 201, r.text
    entry_id: str = r.json()["id"]
    return entry_id


def context_ids(prompt: Prompt) -> list[str]:
    return re.findall(r'kind="lore" id="([0-9a-f-]+)"', prompt.user)


def answer(prompt: Prompt) -> str:
    """A well-behaved model: one candidate citing the notes and every retrieved entry."""
    quote = "Mira paid the ferryman Oskar five gold coins"
    start = NOTES.index(quote)
    candidate = {
        "kind": "event",
        "summary": "Mira paid Oskar",
        "entity_ids": context_ids(prompt),
        "evidence": [{"start": start, "end": start + len(quote), "quote": quote}],
        "confidence": "high",
    }
    return json.dumps({"abstained": False, "candidates": [candidate]})


def extract(
    app: FastAPI,
    world: World,
    body: dict[str, Any] | None = None,
    name: str = "gm",
    key: uuid.UUID | None = None,
) -> httpx2.Response:
    client, token = signed_in(app, name)
    return client.post(
        f"{API}/campaigns/{world.campaign_a}/ai/extractions",
        json=body or {"notes": NOTES},
        headers={**csrf(token), "Operation-Id": str(key or uuid.uuid4())},
    )


def jobs(db: Session) -> int:
    db.expire_all()
    return db.scalar(select(func.count()).select_from(AiJob)) or 0


@pytest.fixture
def entries(app: FastAPI, world: World) -> dict[str, str]:
    return {
        "mira": lore(app, world.campaign_a, "Mira", "A smuggler"),
        "oskar": lore(app, world.campaign_a, "Oskar", "The ferryman"),
        "unrelated": lore(app, world.campaign_a, "Old Mill", "Ruins"),
        "foreign": lore(app, world.campaign_b, "Mira", "Another campaign's Mira"),
    }


def test_extraction_returns_validated_candidates_from_scoped_context(
    app: FastAPI, world: World, entries: dict[str, str]
) -> None:
    provider = MockProvider([answer])
    app.state.ai = provider
    r = extract(app, world)
    assert r.status_code == 201, r.text
    job = r.json()
    assert (job["status"], job["attempts"], job["schema_version"]) == (
        "succeeded",
        1,
        "extraction/1",
    )
    assert {c["entry_id"] for c in job["context"]} == {entries["mira"], entries["oskar"]}
    (candidate,) = job["candidates"]
    assert sorted(candidate["entity_ids"]) == sorted([entries["mira"], entries["oskar"]])
    assert candidate["evidence"][0]["quote"].startswith("Mira paid")
    (prompt,) = provider.prompts
    assert entries["foreign"] not in prompt.user  # never another campaign's lore
    assert entries["unrelated"] not in prompt.user  # only what the notes call for
    assert SECRET_MARKER not in prompt.system + prompt.user  # secrets need an opt-in
    assert job["stale"] is False


def test_gm_secrets_reach_the_provider_only_on_opt_in(
    app: FastAPI, world: World, entries: dict[str, str]
) -> None:
    provider = MockProvider([answer])
    app.state.ai = provider
    assert extract(app, world, {"notes": NOTES, "include_gm_secrets": True}).status_code == 201
    assert f"{SECRET_MARKER} Mira" in provider.prompts[0].user


def test_invalid_output_gets_one_correction_with_codes_only(
    app: FastAPI, world: World, entries: dict[str, str]
) -> None:
    provider = MockProvider(["GARBAGE-OUTPUT {", answer])
    app.state.ai = provider
    job = extract(app, world).json()
    assert (job["status"], job["attempts"]) == ("succeeded", 2)
    retry = provider.prompts[1].user
    assert "malformed_json" in retry
    assert "GARBAGE-OUTPUT" not in retry


def test_twice_invalid_output_fails_visibly_and_changes_nothing(
    app: FastAPI, world: World, entries: dict[str, str], db: Session
) -> None:
    app.state.ai = MockProvider(['{"abstained": false, "candidates": [], "publish": true}', "nope"])
    before = [(e.title, e.revision) for e in db.scalars(select(LoreEntry).order_by(LoreEntry.id))]
    r = extract(app, world)
    assert r.status_code == 201
    job = r.json()
    assert (job["status"], job["error_code"], job["attempts"]) == ("failed", "ai_output_invalid", 2)
    assert job["candidates"] == []
    assert "nope" not in r.text
    db.expire_all()
    assert [
        (e.title, e.revision) for e in db.scalars(select(LoreEntry).order_by(LoreEntry.id))
    ] == before
    assert db.scalar(select(func.count()).select_from(Publication)) == 0


def test_a_replay_neither_creates_a_job_nor_calls_the_provider_again(
    app: FastAPI, world: World, entries: dict[str, str], db: Session
) -> None:
    provider = MockProvider([answer])
    app.state.ai = provider
    key = uuid.uuid4()
    first = extract(app, world, key=key)
    again = extract(app, world, key=key)
    assert again.headers["Operation-Replayed"] == "true"
    assert again.json() == first.json()
    assert len(provider.prompts) == 1
    assert jobs(db) == 1


def test_without_a_provider_extraction_is_unavailable_and_play_continues(
    app: FastAPI, world: World, db: Session
) -> None:
    app.state.ai = NoProvider()
    r = extract(app, world)
    assert (r.status_code, r.json()["error"]["code"]) == (503, "ai_unavailable")
    assert jobs(db) == 0
    lore(app, world.campaign_a, "Still works")
    gm, token = signed_in(app, "gm")
    roll = gm.post(
        f"{API}/campaigns/{world.campaign_a}/rolls",
        json={"expression": "1d20"},
        headers=csrf(token),
    )
    assert roll.status_code == 201


@pytest.mark.parametrize(
    ("failure", "code"),
    [
        (ProviderUnavailable(), "ai_unavailable"),
        (ProviderFailed("upstream said: key sk-live-123 invalid"), "ai_provider_error"),
        (RuntimeError("connection to 10.0.0.5:443 refused"), "ai_provider_error"),
    ],
)
def test_a_provider_failure_is_a_visible_failed_job_without_details(
    app: FastAPI, world: World, entries: dict[str, str], failure: Exception, code: str
) -> None:
    def fail(_: Prompt) -> str:
        raise failure

    app.state.ai = MockProvider([fail])
    r = extract(app, world)
    assert r.status_code == 201
    assert (r.json()["status"], r.json()["error_code"]) == ("failed", code)
    assert "sk-live" not in r.text
    assert "10.0.0.5" not in r.text


def test_only_the_gm_can_use_ai(
    app: FastAPI, world: World, entries: dict[str, str], db: Session
) -> None:
    provider = MockProvider([])
    app.state.ai = provider
    for name, expected in (("alice", 403), ("oscar", 404), ("carol", 404)):
        assert extract(app, world, name=name).status_code == expected
        client, _ = signed_in(app, name)
        assert (
            client.get(f"{API}/campaigns/{world.campaign_a}/ai/extractions").status_code == expected
        )
    assert provider.prompts == []  # no provider call was even attempted
    assert jobs(db) == 0


def test_a_result_becomes_stale_when_its_context_changes(
    app: FastAPI, world: World, entries: dict[str, str]
) -> None:
    app.state.ai = MockProvider([answer])
    job = extract(app, world).json()
    gm, token = signed_in(app, "gm")
    gm.patch(
        f"{API}/campaigns/{world.campaign_a}/lore/{entries['mira']}",
        json={"expected_revision": 1, "summary": "changed"},
        headers=csrf(token),
    )
    again = gm.get(f"{API}/campaigns/{world.campaign_a}/ai/extractions/{job['id']}").json()
    assert again["stale"] is True
    listed = gm.get(f"{API}/campaigns/{world.campaign_a}/ai/extractions").json()
    assert [j["id"] for j in listed] == [job["id"]]


def test_invalid_input_is_refused_without_echo(app: FastAPI, world: World) -> None:
    app.state.ai = MockProvider([])
    for body in ({"notes": ""}, {"notes": "x" * 20_001}, {"notes": NOTES, "model": "gpt-x"}):
        r = extract(app, world, body)
        assert r.status_code == 422
        assert "ferryman" not in r.text


def test_mock_provider_is_refused_in_production() -> None:
    with pytest.raises(ValueError, match="ai_provider"):
        Settings(
            environment="production",
            database_url="postgresql+psycopg://u:p@db/x",
            cookie_secure=True,
            allowed_origins=["https://lf.example"],
            asset_dir="/var/lib/loreforge/assets",
            ai_provider="mock",
        )
