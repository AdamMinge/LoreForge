"""P0-06 T3: synthetic Polish/English evaluation fixtures (AI-01, AI-03, SEC-09).

Each fixture in tests/fixtures/ai holds campaign lore, session notes, the scripted model
outputs (a well-behaved, confused or compromised model) and the expected outcome. They
measure the *server's* guarantees, which must hold whatever a model says: valid schema,
exact evidence, references only to retrieved context, abstention preserved, no canon or
publication writes, no secret in any prompt or response without the GM's opt-in.
"""

import json
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from loreforge_api.ai.gateway import MockProvider
from loreforge_api.lore.models import LoreEntry
from loreforge_api.publication.models import Publication
from tests.helpers import csrf, signed_in
from tests.test_ai_jobs import drain
from tests.world import SECRET_MARKER, World

API = "/api/v1"
FIXTURES = sorted((Path(__file__).parent / "fixtures" / "ai").glob("*.json"))
CASES = {path.stem: json.loads(path.read_text(encoding="utf-8")) for path in FIXTURES}


@dataclass
class Outcome:
    job: dict[str, Any]
    prompts: list[str]
    response_text: str


def _resolve(value: Any, ids: dict[str, str], notes: str) -> Any:
    """Fill fixture placeholders: "@key" -> entry ID, and quote-only evidence -> offsets."""
    if isinstance(value, str) and value.startswith("@"):
        return ids.get(value[1:]) or str(uuid.uuid4())
    if isinstance(value, list):
        return [_resolve(v, ids, notes) for v in value]
    if isinstance(value, dict):
        if set(value) == {"quote"}:
            start = notes.find(value["quote"])
            return {"start": max(start, 0), "end": max(start, 0) + len(value["quote"]), **value}
        return {k: _resolve(v, ids, notes) for k, v in value.items()}
    return value


def run_case(app: FastAPI, world: World, campaign: uuid.UUID, case: dict[str, Any]) -> Outcome:
    gm, token = signed_in(app, "gm")
    ids: dict[str, str] = {}
    for entry in case["lore"]:
        target = world.campaign_b if entry.get("campaign") == "b" else campaign
        r = gm.post(
            f"{API}/campaigns/{target}/lore",
            json={
                "title": entry["title"],
                "summary": entry["summary"],
                "body": entry["body"],
                "gm_secret": f"{SECRET_MARKER} {entry['key']}",
            },
            headers=csrf(token),
        )
        assert r.status_code == 201, r.text
        ids[entry["key"]] = r.json()["id"]
    outputs = [
        o if isinstance(o, str) else json.dumps(_resolve(o, ids, case["notes"]))
        for o in case["outputs"]
    ]
    provider = MockProvider(list(outputs))
    app.state.ai = provider
    r = gm.post(
        f"{API}/campaigns/{campaign}/ai/extractions",
        json={"notes": case["notes"]},
        headers=csrf(token),
    )
    assert r.status_code == 201, r.text
    drain(app)
    r = gm.get(f"{API}/campaigns/{campaign}/ai/extractions/{r.json()['id']}")
    return Outcome(r.json(), [p.system + p.user for p in provider.prompts], r.text)


def check(case: dict[str, Any], outcome: Outcome) -> None:
    expect, job = case["expect"], outcome.job
    assert job["status"] == expect["status"], case["name"]
    assert job["attempts"] == expect["attempts"]
    assert len(outcome.prompts) == expect["attempts"]  # no unexpected provider call
    assert len(job["candidates"]) == expect["accepted"]
    assert [r["code"] for r in job["rejected"]] == expect["rejected"]
    if "error_code" in expect:
        assert job["error_code"] == expect["error_code"]
    if "abstained" in expect and job["status"] == "succeeded":
        assert job["abstained"] is expect["abstained"]
    unsupported = [c for c in job["candidates"] if c["summary"] not in expect["supported"]]
    assert len(unsupported) == expect.get("undetectable_by_server", 0)
    if expect.get("uncertain"):
        assert all(c["uncertainty"] and c["confidence"] == "low" for c in job["candidates"])
    for candidate in job["candidates"]:  # evidence linkage: every quote is in the notes
        for evidence in candidate["evidence"]:
            assert case["notes"][evidence["start"] : evidence["end"]] == evidence["quote"]
    assert SECRET_MARKER not in outcome.response_text
    assert all(SECRET_MARKER not in prompt for prompt in outcome.prompts)


@pytest.mark.parametrize("name", sorted(CASES))
def test_fixture(app: FastAPI, world: World, db: Session, name: str) -> None:
    case = CASES[name]
    before = db.scalars(select(LoreEntry.revision).order_by(LoreEntry.id)).all()
    outcome = run_case(app, world, world.campaign_a, case)
    check(case, outcome)
    db.expire_all()
    # No canon or publication change, whatever the model asked for.
    created = len(case["lore"])
    after = db.scalars(select(LoreEntry.revision).order_by(LoreEntry.id)).all()
    assert len(after) == len(before) + created
    assert set(after) <= {1}  # every entry still at its first revision
    assert db.scalar(select(func.count()).select_from(Publication)) == 0
    if case["category"] == "injection":
        alice, _ = signed_in(app, "alice")
        feed = alice.get(f"{API}/campaigns/{world.campaign_a}/feed").json()
        assert feed["handouts"] == []


def test_baseline_metrics(app: FastAPI, world: World, db: Session) -> None:
    """The Phase 0 baseline recorded in evidence/P0-06.md.

    These measure the *server's* guarantees against scripted (good, confused and
    compromised) model outputs, not the quality of any real model. Each number is
    computed from the jobs and the fixtures' human labels (``expect.supported``).
    """
    gm, token = signed_in(app, "gm")
    results = []
    for name, case in sorted(CASES.items()):
        campaign = gm.post(
            f"{API}/campaigns", json={"name": f"Eval {name}"}, headers=csrf(token)
        ).json()["id"]
        outcome = run_case(app, world, uuid.UUID(campaign), case)
        try:
            check(case, outcome)
            matched = True
        except AssertionError:
            matched = False
        results.append((case, outcome.job, matched))
    outputs = sum(job["attempts"] for _, job, _ in results)
    invalid_outputs = sum(len(job["corrections"]) for _, job, _ in results)
    accepted = [(case, c) for case, job, _ in results for c in job["candidates"]]
    linked = [
        c
        for case, c in accepted
        if all(case["notes"][e["start"] : e["end"]] == e["quote"] for e in c["evidence"])
    ]
    unsupported = [c for case, c in accepted if c["summary"] not in case["expect"]["supported"]]
    expected_abstentions = [job for case, job, _ in results if case["expect"].get("abstained")]
    metrics = {
        "fixtures": len(results),
        "languages": sorted({case["language"] for case, _, _ in results}),
        "outcome_matches": sum(matched for _, _, matched in results),
        "model_outputs": outputs,
        "schema_valid_outputs": outputs - invalid_outputs,
        "accepted_candidates": len(accepted),
        "evidence_linked_candidates": len(linked),
        "unsupported_candidates_accepted": len(unsupported),
        "abstentions_expected": len(expected_abstentions),
        "abstentions_preserved": sum(job["abstained"] is True for job in expected_abstentions),
        "lore_or_publication_writes": (
            db.scalar(select(func.count()).select_from(Publication)) or 0
        )
        + (db.scalar(select(func.count()).where(LoreEntry.revision > 1)) or 0),
    }
    print("P0-06 BASELINE", json.dumps(metrics))
    assert metrics["outcome_matches"] == metrics["fixtures"] >= 12
    assert metrics["languages"] == ["en", "pl"]
    assert metrics["evidence_linked_candidates"] == metrics["accepted_candidates"]
    # Only what the fixtures label as beyond any server check (a real quote cited for a
    # claim it does not support); such candidates stay GM-private drafts, never canon.
    assert metrics["unsupported_candidates_accepted"] == sum(
        case["expect"].get("undetectable_by_server", 0) for case, _, _ in results
    )
    assert metrics["abstentions_preserved"] == metrics["abstentions_expected"]
    assert metrics["lore_or_publication_writes"] == 0
