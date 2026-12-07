#!/usr/bin/env bash
# Browser journeys (Playwright + local Google Chrome).
#   scripts/e2e.sh          dev stack (infra/compose.yaml) as project "loreforge-e2e" on
#                           http://127.0.0.1:25173 (Vite) / 28000 (API)
#   scripts/e2e.sh --https  production stack (infra/compose.prod.yaml) as project
#                           "loreforge-e2e-https" on https://loreforge.test:28443. Chrome
#                           trusts the stack's CA through its own NSS database, the same
#                           one-time step a player performs (no certificate errors ignored).
# Neither mode touches the dev stack's data. Extra arguments go to `playwright test`.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MODE=dev
if [ "${1:-}" = "--https" ]; then MODE=https; shift; fi
rand() { python3 -c 'import secrets; print(secrets.token_hex(16))'; }
(cd "$ROOT/e2e" && [ -d node_modules ] || npm ci --no-fund --no-audit >/dev/null)

check_logs() {  # check_logs <logfile> <secrets-file> <secret>...
  local logs="$1" recorded=() status=0
  mapfile -t recorded < "$2"
  shift 2
  if [ "${#recorded[@]}" -eq 0 ]; then
    echo "FAIL: the journeys recorded no session or CSRF tokens to look for" >&2
    status=1
  fi
  echo "session/CSRF tokens checked: ${#recorded[@]}"
  for secret in "$@" "${recorded[@]}" "synthetic-e2e-player-pw"; do
    if [ -n "$secret" ] && grep -qF -- "$secret" "$logs"; then
      echo "FAIL: a password or session secret appeared in service logs" >&2
      status=1
    fi
  done
  echo "log lines checked: $(wc -l < "$logs"); secrets found: none unless FAIL above"
  return "$status"
}

if [ "$MODE" = https ]; then
  source "$ROOT/scripts/lib/prod-stack.sh"
  trap prod_down EXIT
  prod_up loreforge-e2e-https
  CHROME_HOME="$PROD_WORK/chrome-home"
  mkdir -p "$CHROME_HOME/.pki/nssdb"
  # certutil is not needed on the host: a throwaway container writes the NSS database.
  docker run --rm -e DEBIAN_FRONTEND=noninteractive -v "$CHROME_HOME/.pki/nssdb:/nss" \
    -v "$PROD_CA:/ca.crt:ro" debian:stable-slim \
    sh -c "apt-get update -qq >/dev/null && apt-get install -y -qq libnss3-tools >/dev/null 2>&1 \
      && certutil -N -d sql:/nss --empty-password \
      && certutil -A -d sql:/nss -n loreforge-e2e-root -t C,, -i /ca.crt \
      && chown -R $(id -u):$(id -g) /nss" >/dev/null
  status=0
  (cd "$ROOT/e2e" && E2E_BASE_URL="$PROD_ORIGIN" E2E_GM_EMAIL="gm@example.test" \
    E2E_GM_PASSWORD="$PROD_GM_PASSWORD" E2E_SECRETS_FILE="$PROD_WORK/secrets.txt" E2E_CHROME_HOME="$CHROME_HOME" \
    E2E_HOST_RULES="MAP $PROD_HOST 127.0.0.1" E2E_COMPOSE="${PROD_COMPOSE[*]}" \
    E2E_NODE_HOSTS="$PROD_HOST=127.0.0.1" NODE_EXTRA_CA_CERTS="$PROD_CA" \
    NODE_OPTIONS="--require $ROOT/e2e/dns-map.cjs" \
    npx playwright test "$@") || status=$?
  "${PROD_COMPOSE[@]}" logs --no-color > "$PROD_WORK/logs.txt" 2>&1
  touch "$PROD_WORK/secrets.txt"
  check_logs "$PROD_WORK/logs.txt" "$PROD_WORK/secrets.txt" "$PROD_GM_PASSWORD" "$PROD_DB_PASSWORD" || status=1
  exit "$status"
fi

WORK="$(mktemp -d)"
ENV_FILE="$WORK/e2e.env"
COMPOSE=(docker compose -p loreforge-e2e -f "$ROOT/infra/compose.yaml" --env-file "$ENV_FILE")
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

status=0
(cd "$ROOT/e2e" && E2E_BASE_URL="http://127.0.0.1:25173" E2E_GM_EMAIL="gm@example.test" \
  E2E_GM_PASSWORD="$GM_PASSWORD" E2E_SECRETS_FILE="$WORK/secrets.txt" npx playwright test "$@") || status=$?

"${COMPOSE[@]}" logs --no-color > "$WORK/logs.txt" 2>&1
DB_PASSWORD="$(grep '^POSTGRES_PASSWORD=' "$ENV_FILE" | cut -d= -f2)"
touch "$WORK/secrets.txt"
check_logs "$WORK/logs.txt" "$WORK/secrets.txt" "$GM_PASSWORD" "$DB_PASSWORD" || status=1
exit "$status"
