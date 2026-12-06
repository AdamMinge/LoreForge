#!/usr/bin/env bash
# Browser journeys (Playwright + local Google Chrome) against a disposable compose
# project "loreforge-e2e" on ports 28000/25173. Does not touch the dev stack's data.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORK="$(mktemp -d)"
ENV_FILE="$WORK/e2e.env"
COMPOSE=(docker compose -p loreforge-e2e -f "$ROOT/infra/compose.yaml" --env-file "$ENV_FILE")
rand() { python3 -c 'import secrets; print(secrets.token_hex(16))'; }

cleanup() {
  "${COMPOSE[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
  rm -r -- "$WORK"
}
trap cleanup EXIT

GM_PASSWORD="$(rand)"
cat > "$ENV_FILE" <<ENV
POSTGRES_USER=loreforge
POSTGRES_DB=loreforge
POSTGRES_PASSWORD=$(rand)
LOREFORGE_ENVIRONMENT=development
LOREFORGE_API_HOST_PORT=28000
LOREFORGE_WEB_HOST_PORT=25173
ENV

"${COMPOSE[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
"${COMPOSE[@]}" up -d --build --wait >/dev/null 2>&1
printf '%s\n' "$GM_PASSWORD" | "${COMPOSE[@]}" exec -T api \
  python -m loreforge_api.identity.cli bootstrap-owner \
  --email gm@example.test --display-name GM --workspace-name "E2E Workspace" --password-stdin

(cd "$ROOT/e2e" && [ -d node_modules ] || npm ci --no-fund --no-audit >/dev/null)
status=0
(cd "$ROOT/e2e" && E2E_BASE_URL="http://127.0.0.1:25173" E2E_GM_EMAIL="gm@example.test" \
  E2E_GM_PASSWORD="$GM_PASSWORD" npx playwright test "$@") || status=$?

# Log hygiene: no password used in this run may appear in any service log.
"${COMPOSE[@]}" logs --no-color > "$WORK/logs.txt" 2>&1
DB_PASSWORD="$(grep '^POSTGRES_PASSWORD=' "$ENV_FILE" | cut -d= -f2)"
for secret in "$GM_PASSWORD" "$DB_PASSWORD" "synthetic-e2e-player-pw"; do
  if grep -qF -- "$secret" "$WORK/logs.txt"; then
    echo "FAIL: a password appeared in service logs" >&2
    status=1
  fi
done
echo "log lines checked: $(wc -l < "$WORK/logs.txt"); passwords found: none unless FAIL above"
exit "$status"
