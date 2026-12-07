#!/usr/bin/env bash
# Encrypted backup of a running Loreforge production stack (P0-08, ADR-0011).
#
#   scripts/backup.sh <compose-project> <env-file> <out-dir> --passphrase-file <file>
#
# Writes <out-dir>/loreforge-<UTC timestamp>.tar.gpg (AES256, integrity-protected) and a
# readable copy of its manifest next to it, both mode 600. The archive holds:
#   database.dump   pg_dump --format=custom, consistent as of one exported snapshot
#   assets.tar      the private asset volume, taken after the dump (assets are written
#                   before their rows commit and never modified, so every row has its file;
#                   half-written uploads, *.tmp, are left out)
#   caddy-data.tar  the proxy's CA root and key, so player devices keep trusting it
#   manifest.json   Alembic revision and row counts (from the dump's snapshot), rules and
#                   AI contract versions, image ids, config key names, file checksums
# The env file's values are never copied: they belong to the server's secret store.
# Plaintext exists only in a mode-700 staging directory on this machine
# (LOREFORGE_BACKUP_TMP, default /var/tmp), removed on exit; <out-dir> only ever receives
# the encrypted archive and the manifest, so it may be a NAS or removable disk.
set -euo pipefail
umask 077

usage() {
  echo "usage: $0 <compose-project> <env-file> <out-dir> --passphrase-file <file>" >&2
  exit 2
}
[ $# -eq 5 ] && [ "$4" = --passphrase-file ] || usage
PROJECT="$1" ENV_FILE="$2" OUT="$3" PASSPHRASE_FILE="$5"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MANIFEST_PY="$ROOT/apps/api/src/loreforge_api/ops/manifest.py"
STAGE_PARENT="${LOREFORGE_BACKUP_TMP:-/var/tmp}"

die() { echo "backup: FAIL $*" >&2; exit 1; }
[ -r "$ENV_FILE" ] || die "cannot read env file $ENV_FILE"
[ -s "$PASSPHRASE_FILE" ] || die "passphrase file $PASSPHRASE_FILE is missing or empty"
[ -z "$(find "$PASSPHRASE_FILE" -perm /077)" ] ||
  die "passphrase file $PASSPHRASE_FILE is readable by others (chmod 600 it)"
mkdir -p "$OUT"
[ -d "$OUT" ] && [ -w "$OUT" ] || die "cannot write to $OUT"
[ -d "$STAGE_PARENT" ] && [ -w "$STAGE_PARENT" ] || die "cannot stage in $STAGE_PARENT (LOREFORGE_BACKUP_TMP)"

COMPOSE=(docker compose -p "$PROJECT" -f "$ROOT/infra/compose.prod.yaml" --env-file "$ENV_FILE")
for service in db api proxy; do
  [ -n "$("${COMPOSE[@]}" ps -q --status running "$service")" ] || die "service $service is not running"
done

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
NAME="loreforge-$STAMP"
[ ! -e "$OUT/$NAME.tar.gpg" ] && [ ! -e "$OUT/$NAME.tar.gpg.part" ] || die "$OUT/$NAME.tar.gpg already exists"
STAGE="$(mktemp -d "$STAGE_PARENT/loreforge-backup.XXXXXX")"
SNAP_PID=""
cleanup() {
  [ -n "$SNAP_PID" ] && kill "$SNAP_PID" 2>/dev/null || true
  rm -f -- "$OUT/$NAME.tar.gpg.part"
  rm -rf -- "$STAGE"
}
trap cleanup EXIT
mkdir "$STAGE/backup" "$STAGE/gnupg"
started=$SECONDS

# 1. Database. A psql session exports a REPEATABLE READ snapshot and keeps it open while
#    pg_dump streams that snapshot to this host (no dump file inside the container, and
#    pg_dump's own exit status decides); the same session then counts every table.
coproc SNAP {
  "${COMPOSE[@]}" exec -T db sh -c \
    'exec psql -X -q -At -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' 2>"$STAGE/psql.log"
}
exec {to_psql}>&"${SNAP[1]}" {from_psql}<&"${SNAP[0]}"
printf '%s\n' "BEGIN ISOLATION LEVEL REPEATABLE READ, READ ONLY;" "SELECT pg_export_snapshot();" >&"$to_psql"
snapshot=""
read -r -t 60 snapshot <&"$from_psql" || true
[[ "$snapshot" =~ ^[0-9A-F-]+$ ]] || die "could not export a database snapshot: $(cat "$STAGE/psql.log")"
"${COMPOSE[@]}" exec -T db sh -c \
  'exec pg_dump --format=custom --snapshot="$0" -U "$POSTGRES_USER" -d "$POSTGRES_DB"' "$snapshot" \
  > "$STAGE/backup/database.dump" || die "pg_dump failed; no backup was written"
python3 -I "$MANIFEST_PY" sql >&"$to_psql"
read -r counts <&"$from_psql" || die "could not count rows: $(cat "$STAGE/psql.log")"
printf '%s\n' "$counts" > "$STAGE/database.json"
printf 'COMMIT;\n\\q\n' >&"$to_psql"
wait "$SNAP_PID" || die "the snapshot session failed: $(cat "$STAGE/psql.log")"
SNAP_PID=""
exec {to_psql}>&- {from_psql}<&-
echo "backup: database dumped ($(stat -c %s "$STAGE/backup/database.dump") bytes)"

# 2. Private assets, after the dump. Uploads keep landing while this runs: their files
#    either appear whole (harmless orphans without rows in the dump) or are skipped;
#    GNU tar's "changed as we read it" exit status 1 is expected, 2 or more is a failure.
"${COMPOSE[@]}" exec -T api sh -c 'tar -C /var/lib/loreforge/assets --exclude="*.tmp" \
  --warning=no-file-changed --warning=no-file-removed -cf - .; status=$?;
  [ "$status" -le 1 ] || exit "$status"' > "$STAGE/backup/assets.tar" || die "archiving assets failed"
# 3. The proxy's CA (and its certificates).
"${COMPOSE[@]}" exec -T proxy tar -C /data -cf - caddy > "$STAGE/backup/caddy-data.tar" ||
  die "archiving the proxy CA failed"

# 4. Versions, images and the manifest.
"${COMPOSE[@]}" exec -T api python -m loreforge_api.ops.inventory versions > "$STAGE/versions.json"
{
  printf '{'
  sep=""
  for service in db api worker proxy; do
    id="$("${COMPOSE[@]}" ps -q "$service")"
    [ -n "$id" ] || continue
    printf '%s"%s": "%s"' "$sep" "$service" "$(docker inspect -f '{{.Config.Image}}@{{.Image}}' "$id")"
    sep=", "
  done
  printf '}\n'
} > "$STAGE/images.json"
python3 -I "$MANIFEST_PY" build --dir "$STAGE/backup" --created-at "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
  --database "$STAGE/database.json" --versions "$STAGE/versions.json" \
  --images "$STAGE/images.json" --env-file "$ENV_FILE" > "$STAGE/backup/manifest.json"
python3 -I "$MANIFEST_PY" verify --dir "$STAGE/backup"

# 5. Encrypt straight into <out-dir> (.part, then renamed). A private GNUPGHOME keeps the
#    operator's keyring untouched.
tar -C "$STAGE" -cf - backup |
  GNUPGHOME="$STAGE/gnupg" gpg --batch --quiet --yes --pinentry-mode loopback \
    --passphrase-file "$PASSPHRASE_FILE" --symmetric --cipher-algo AES256 \
    --s2k-digest-algo SHA512 --s2k-mode 3 --s2k-count 65011712 \
    --output "$OUT/$NAME.tar.gpg.part"
mv "$OUT/$NAME.tar.gpg.part" "$OUT/$NAME.tar.gpg"
cp "$STAGE/backup/manifest.json" "$OUT/$NAME.manifest.json"
chmod 600 "$OUT/$NAME.tar.gpg" "$OUT/$NAME.manifest.json"

echo "backup: wrote $OUT/$NAME.tar.gpg ($(stat -c %s "$OUT/$NAME.tar.gpg") bytes) in $((SECONDS - started)) s"
echo "backup: manifest $OUT/$NAME.manifest.json"
