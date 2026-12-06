"""Prints the API's OpenAPI document (deterministic JSON) for contract generation.

Usage: ``python -m loreforge_api.openapi_export > contracts/openapi.json``
"""

import json
import sys
from typing import Any

from loreforge_api.config import Settings
from loreforge_api.main import create_app


def openapi_document() -> dict[str, Any]:
    # Placeholder settings: building the schema never connects to a database.
    settings = Settings(
        database_url="postgresql+psycopg://contract:unused@127.0.0.1:1/none",
        environment="development",
    )
    app = create_app(settings)
    document = app.openapi()
    app.state.engine.dispose()
    return document


def render() -> str:
    return json.dumps(openapi_document(), indent=2, sort_keys=True) + "\n"


if __name__ == "__main__":
    sys.stdout.write(render())
