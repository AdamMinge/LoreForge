#!/usr/bin/env bash
# Runs the API checks: ruff, mypy and pytest against a fresh disposable PostgreSQL.
# Usage: scripts/test-api.sh [extra pytest args]
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE=(docker compose -f "$ROOT/infra/compose.test.yaml")

export LOREFORGE_TEST_DB_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_hex(16))')"
cleanup() { "${COMPOSE[@]}" down -v --remove-orphans >/dev/null 2>&1 || true; }
trap cleanup EXIT

cleanup
"${COMPOSE[@]}" up -d --wait --quiet-pull >/dev/null 2>&1
export LOREFORGE_TEST_ADMIN_DATABASE_URL="postgresql+psycopg://loreforge_test:${LOREFORGE_TEST_DB_PASSWORD}@127.0.0.1:55432/postgres"

cd "$ROOT/apps/api"
if [ "${SKIP_STATIC:-0}" != "1" ]; then  # SKIP_STATIC=1: tests only (dev loop)
  uv run ruff check .
  uv run ruff format --check .
  uv run mypy src tests
fi
uv run pytest "$@"
