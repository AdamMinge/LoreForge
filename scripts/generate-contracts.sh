#!/usr/bin/env bash
# Regenerates contracts/openapi.json from the API and the web client's TS types from it.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
test -x "$ROOT/tools/contracts/node_modules/.bin/openapi-typescript" || (cd "$ROOT/tools/contracts" && npm ci --no-fund --no-audit >/dev/null)
(cd "$ROOT/apps/api" && uv run python -m loreforge_api.openapi_export) > "$ROOT/contracts/openapi.json"
"$ROOT/tools/contracts/node_modules/.bin/openapi-typescript" "$ROOT/contracts/openapi.json" -o "$ROOT/apps/web/src/api/schema.d.ts" --default-non-nullable=false >/dev/null
echo "contracts regenerated"
