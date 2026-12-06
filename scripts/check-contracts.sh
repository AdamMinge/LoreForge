#!/usr/bin/env bash
# Fails if the committed contract or generated TS types differ from what the API produces.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
test -x "$ROOT/tools/contracts/node_modules/.bin/openapi-typescript" || (cd "$ROOT/tools/contracts" && npm ci --no-fund --no-audit >/dev/null)
TMP="$(mktemp -d)"
trap 'rm -r -- "$TMP"' EXIT
(cd "$ROOT/apps/api" && uv run python -m loreforge_api.openapi_export) > "$TMP/openapi.json"
"$ROOT/tools/contracts/node_modules/.bin/openapi-typescript" "$TMP/openapi.json" -o "$TMP/schema.d.ts" --default-non-nullable=false >/dev/null
diff -u "$ROOT/contracts/openapi.json" "$TMP/openapi.json"
diff -u "$ROOT/apps/web/src/api/schema.d.ts" "$TMP/schema.d.ts"
echo "contracts up to date"
