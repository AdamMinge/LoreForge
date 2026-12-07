#!/usr/bin/env bash
# Shared helpers: bring up a disposable copy of the production stack (infra/compose.prod.yaml)
# with generated secrets, the internal CA, and a bootstrap GM. Source, then call prod_up.
# Exposes: PROD_COMPOSE (array), PROD_ORIGIN, PROD_HOST, PROD_HTTPS_PORT, PROD_HTTP_PORT,
#          PROD_CA (path to the CA root), PROD_GM_PASSWORD, PROD_DB_PASSWORD, PROD_WORK.
set -euo pipefail

PROD_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PROD_HOST="loreforge.test"
PROD_HTTPS_PORT=28443
PROD_HTTP_PORT=28080
PROD_ORIGIN="https://$PROD_HOST:$PROD_HTTPS_PORT"

_rand() { python3 -c 'import secrets; print(secrets.token_hex(16))'; }

prod_down() {
  "${PROD_COMPOSE[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
  [ -n "${PROD_WORK:-}" ] && rm -r -- "$PROD_WORK"
}

prod_up() {
  local project="$1"
  PROD_WORK="$(mktemp -d)"
  local env_file="$PROD_WORK/prod.env"
  PROD_GM_PASSWORD="$(_rand)"
  PROD_DB_PASSWORD="$(_rand)"
  cat > "$env_file" <<ENV
POSTGRES_USER=loreforge
POSTGRES_DB=loreforge
POSTGRES_PASSWORD=$PROD_DB_PASSWORD
LOREFORGE_SITE_ADDRESS=$PROD_HOST
LOREFORGE_PUBLIC_ORIGIN=$PROD_ORIGIN
LOREFORGE_HTTPS_PORT=$PROD_HTTPS_PORT
LOREFORGE_HTTP_PORT=$PROD_HTTP_PORT
LOREFORGE_BIND_ADDRESS=127.0.0.1
LOREFORGE_EDGE_SUBNET=172.31.251.0/28
LOREFORGE_EDGE_DYNAMIC_RANGE=172.31.251.8/29
LOREFORGE_PROXY_IP=172.31.251.2
LOREFORGE_AI_PROVIDER=none
ENV
  chmod 600 "$env_file"
  PROD_COMPOSE=(docker compose -p "$project" -f "$PROD_ROOT/infra/compose.prod.yaml" --env-file "$env_file")
  "${PROD_COMPOSE[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
  "${PROD_COMPOSE[@]}" up -d --build --wait >"$PROD_WORK/up.log" 2>&1 || {
    cat "$PROD_WORK/up.log" >&2
    "${PROD_COMPOSE[@]}" logs --no-color --tail=50 >&2
    return 1
  }
  printf '%s\n' "$PROD_GM_PASSWORD" | "${PROD_COMPOSE[@]}" exec -T api \
    python -m loreforge_api.identity.cli bootstrap-owner \
    --email gm@example.test --display-name GM --workspace-name "Prod Workspace" --password-stdin \
    >/dev/null
  PROD_CA="$PROD_WORK/root.crt"
  # Caddy creates its CA on first start; wait for the root to exist, then copy it out:
  # this is the file a GM hands to players (option A).
  for _ in $(seq 1 50); do
    "${PROD_COMPOSE[@]}" cp proxy:/data/caddy/pki/authorities/local/root.crt "$PROD_CA" \
      >/dev/null 2>&1 && break
    sleep 0.2
  done
  [ -s "$PROD_CA" ]
}

# curl that verifies the chain against the internal CA and resolves the test name locally.
prod_curl() {
  curl -sS --cacert "$PROD_CA" \
    --resolve "$PROD_HOST:$PROD_HTTPS_PORT:127.0.0.1" \
    --resolve "$PROD_HOST:$PROD_HTTP_PORT:127.0.0.1" "$@"
}
