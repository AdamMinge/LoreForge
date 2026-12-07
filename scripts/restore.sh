#!/usr/bin/env bash
# Restore an encrypted Loreforge backup into a CLEAN compose project (P0-08, ADR-0011).
#
#   scripts/restore.sh <archive.tar.gpg> <compose-project> <env-file> --passphrase-file <file>
#
# Refuses: a project that already has containers or volumes, a wrong passphrase or a
# damaged archive (gpg's integrity check), files that differ from the manifest, and a
# non-empty database. Then: pg_restore in one transaction; the restored row counts and
# Alembic revision must equal the manifest; asset and CA volumes are restored; migrations
# run (a no-op at the same revision, forward for an older backup); every asset row must
# have its file with the recorded SHA-256; the services start.
# Sessions are restored as they are: see docs/runbooks/backup-restore.md before restoring
# onto a different host.
set -euo pipefail
umask 077

usage() {
  echo "usage: $0 <archive.tar.gpg> <compose-project> <env-file> --passphrase-file <file>" >&2
  exit 2
}
[ $# -eq 5 ] && [ "$4" = --passphrase-file ] || usage
ARCHIVE="$1" PROJECT="$2" ENV_FILE="$3" PASSPHRASE_FILE="$5"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MANIFEST_PY="$ROOT/apps/api/src/loreforge_api/ops/manifest.py"

die() { echo "restore: FAIL $*" >&2; exit 1; }
[ -r "$ARCHIVE" ] || die "cannot read $ARCHIVE"
[ -r "$ENV_FILE" ] || die "cannot read env file $ENV_FILE"
[ -s "$PASSPHRASE_FILE" ] || die "passphrase file $PASSPHRASE_FILE is missing or empty"

COMPOSE=(docker compose -p "$PROJECT" -f "$ROOT/infra/compose.prod.yaml" --env-file "$ENV_FILE")
label="com.docker.compose.project=$PROJECT"
if [ -n "$(docker ps -aq --filter "label=$label")$(docker volume ls -q --filter "label=$label")" ]; then
  die "project '$PROJECT' already has containers or volumes; restore only into a clean project"
fi

STAGE="$(mktemp -d)"
trap 'rm -rf -- "$STAGE"' EXIT
mkdir "$STAGE/gnupg"
started=$SECONDS

# 1. Decrypt and unpack; gpg fails on a wrong passphrase or any modification.
GNUPGHOME="$STAGE/gnupg" gpg --batch --quiet --pinentry-mode loopback \
  --passphrase-file "$PASSPHRASE_FILE" --decrypt "$ARCHIVE" > "$STAGE/archive.tar" 2>"$STAGE/gpg.log" ||
  die "cannot decrypt $ARCHIVE (wrong passphrase or damaged archive): $(tr '\n' ' ' < "$STAGE/gpg.log")"
tar -C "$STAGE" --no-same-owner -xf "$STAGE/archive.tar" backup
rm -f "$STAGE/archive.tar"
BACKUP="$STAGE/backup"
python3 -I "$MANIFEST_PY" verify --dir "$BACKUP" || die "the backup does not match its manifest"
echo "restore: archive decrypted and verified against its manifest"

# From here on the project has volumes: on failure, inspect it, then remove it with
#   docker compose -p <project> -f infra/compose.prod.yaml --env-file <env> down -v
fail_after_start() { die "$* (the partial project '$PROJECT' was left for inspection)"; }

# 2. A fresh, empty database.
"${COMPOSE[@]}" build --quiet >/dev/null
"${COMPOSE[@]}" up -d --wait db >/dev/null 2>&1 || fail_after_start "the database did not start"
psql_db() { "${COMPOSE[@]}" exec -T db sh -c 'psql -X -q -At -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'; }
tables="$(echo "SELECT count(*) FROM pg_tables WHERE schemaname = 'public';" | psql_db)"
[ "$tables" = 0 ] || fail_after_start "the target database is not empty ($tables tables)"

# 3. Restore the dump in one transaction, then compare with the manifest before migrating.
"${COMPOSE[@]}" exec -T db sh -c 'cat > /tmp/loreforge-restore.dump' < "$BACKUP/database.dump"
"${COMPOSE[@]}" exec -T db sh -c 'pg_restore --exit-on-error --single-transaction --no-owner \
  --no-privileges -U "$POSTGRES_USER" -d "$POSTGRES_DB" /tmp/loreforge-restore.dump; status=$?;
  rm -f /tmp/loreforge-restore.dump; exit $status' || fail_after_start "pg_restore failed"
python3 -I "$MANIFEST_PY" sql | psql_db > "$STAGE/restored.json"
python3 -I "$MANIFEST_PY" compare --manifest "$BACKUP/manifest.json" --database "$STAGE/restored.json" ||
  fail_after_start "the restored database differs from the backup"
echo "restore: database restored; revision and row counts match the manifest"

# 4. Asset and CA volumes, written by the services' own unprivileged users.
"${COMPOSE[@]}" run --rm --no-deps -T api tar -C /var/lib/loreforge/assets -xf - \
  < "$BACKUP/assets.tar" 2>"$STAGE/run.log" || fail_after_start "restoring assets failed: $(tail -3 "$STAGE/run.log")"
"${COMPOSE[@]}" run --rm --no-deps -T --entrypoint tar proxy -C /data -xf - \
  < "$BACKUP/caddy-data.tar" 2>"$STAGE/run.log" || fail_after_start "restoring the CA failed: $(tail -3 "$STAGE/run.log")"

# 5. Migrations (via the migrate service) and the services.
"${COMPOSE[@]}" up -d --wait >"$STAGE/up.log" 2>&1 || {
  tail -20 "$STAGE/up.log" >&2
  fail_after_start "the services did not start"
}
after="$(echo "SELECT version_num FROM alembic_version;" | psql_db)"
before="$(python3 -I -c 'import json, sys; print(json.load(open(sys.argv[1]))["alembic_revision"])' "$BACKUP/manifest.json")"
if [ "$after" = "$before" ]; then
  echo "restore: schema at $after (no migration needed)"
else
  echo "restore: schema migrated forward from $before to $after"
fi

# 6. Every asset row has its file, byte for byte.
"${COMPOSE[@]}" exec -T api python -m loreforge_api.ops.inventory assets > "$STAGE/assets.json" ||
  fail_after_start "asset check failed: $(cat "$STAGE/assets.json")"
python3 -I - "$STAGE/assets.json" <<'PY'
import json, sys
r = json.load(open(sys.argv[1]))
print(f"restore: {r['verified']}/{r['rows']} assets verified by SHA-256; {len(r['orphans'])} "
      "orphan file(s) without a row (uploads after the dump; harmless)")
PY

echo "restore: done in $((SECONDS - started)) s; project '$PROJECT' is running"
