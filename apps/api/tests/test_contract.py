"""The committed OpenAPI contract (consumed by the web client) matches the server."""

from pathlib import Path

from loreforge_api.openapi_export import render

CONTRACT = Path(__file__).resolve().parents[3] / "contracts" / "openapi.json"


def test_committed_openapi_contract_is_current() -> None:
    assert CONTRACT.read_text() == render(), (
        "contracts/openapi.json is stale: run scripts/generate-contracts.sh"
    )


def test_contract_exposes_no_secret_defaults() -> None:
    text = render()
    assert "unused@127.0.0.1" not in text
    assert "postgresql" not in text
