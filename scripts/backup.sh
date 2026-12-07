#!/usr/bin/env bash
# Encrypted backup of a running Loreforge production stack (P0-08, ADR-0011).
#
#   scripts/backup.sh <compose-project> <env-file> <out-dir> --passphrase-file <file>
#
# Writes <out-dir>/loreforge-<UTC timestamp>.tar.gpg (AES256, integrity-protected) and a
# readable copy of its manifest next to it, both mode 600. The archive holds:
#   database.dump   pg_dump --format=custom, consistent as of one snapshot
#   assets.tar      the private asset volume, taken after the dump (assets are written
#                   before their rows commit and never modified, so every row has its file)
#   caddy-data.tar  the proxy's CA root and key, so player devices keep trusting it
#   manifest.json   Alembic revision and row counts (from the dump's snapshot), rules and
#                   AI contract versions, image ids, config key names, file checksums
# The env file's values are never copied: they belong to the server's secret store.
# Plaintext exists only in a mode-700 staging directory inside <out-dir>, removed on exit.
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

die() { echo "backup: $*" >&2; exit 1; }
[ -r "$ENV_FILE" ] || die "cannot read env file $ENV_FILE"
[ -s "$PASSPHRASE_FILE" ] || die "passphrase file $PASSPHRASE_FILE is missing or empty"
[ -z "$(find "$PASSPHRASE_FILE" -perm /077)" ] ||
  die "passphrase file $PASSPHRASE_FILE is readable by others (chmod 600 it)"
mkdir -p "$OUT"
[ -d "$OUT" ] && [ -w "$OUT" ] || die "cannot write to $OUT"

COMPOSE=(docker compose -p "$PROJECT" -f "$ROOT/infra/compose.prod.yaml" --env-file "$ENV_FILE")
for service in db api proxy; do
  [ -n "$("${COMPOSE[@]}" ps -q --status running "$service")" ] || die "service $service is not running"
done

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
NAME="loreforge-$STAMP"
STAGE="$(mktemp -d "$OUT/.staging-$STAMP.XXXXXX")"
DUMP_IN_DB="/tmp/loreforge-backup-$STAMP.dump"
cleanup() {
  "${COMPOSE[@]}" exec -T db rm -f "$DUMP_IN_DB" >/dev/null 2>&1 || true
  rm -rf -- "$STAGE"
}
trap cleanup EXIT
mkdir "$STAGE/backup" "$STAGE/gnupg"
started=$SECONDS

# 1. Database: dump and row counts inside one REPEATABLE READ snapshot.
"${COMPOSE[@]}" exec -T db sh -c \
  'psql -X -q -At -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' > "$STAGE/database.json" <<SQL
BEGIN ISOLATION LEVEL REPEATABLE READ, READ ONLY;
SELECT pg_export_snapshot() AS snapshot \gset
\setenv LF_SNAPSHOT :snapshot
\! pg_dump --format=custom --snapshot="\$LF_SNAPSHOT" -U "\$POSTGRES_USER" -d "\$POSTGRES_DB" -f $DUMP_IN_DB
$(python3 -I "$MANIFEST_PY" sql)
COMMIT;
SQL
"${COMPOSE[@]}" exec -T db cat "$DUMP_IN_DB" > "$STAGE/backup/database.dump"
"${COMPOSE[@]}" exec -T db rm -f "$DUMP_IN_DB"
[ -s "$STAGE/backup/database.dump" ] || die "the database dump is empty"
echo "backup: database dumped ($(stat -c %s "$STAGE/backup/database.dump") bytes)"

# 2. Private assets, after the dump. 3. The proxy's CA (and its certificates).
"${COMPOSE[@]}" exec -T api tar -C /var/lib/loreforge/assets -cf - . > "$STAGE/backup/assets.tar"
"${COMPOSE[@]}" exec -T proxy tar -C /data -cf - caddy > "$STAGE/backup/caddy-data.tar"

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

# 5. Encrypt. A private GNUPGHOME keeps the operator's keyring untouched.
tar -C "$STAGE" -cf - backup |
  GNUPGHOME="$STAGE/gnupg" gpg --batch --quiet --yes --pinentry-mode loopback \
    --passphrase-file "$PASSPHRASE_FILE" --symmetric --cipher-algo AES256 \
    --s2k-digest-algo SHA512 --s2k-mode 3 --s2k-count 65011712 \
    --output "$STAGE/archive.gpg"
mv "$STAGE/archive.gpg" "$OUT/$NAME.tar.gpg"
cp "$STAGE/backup/manifest.json" "$OUT/$NAME.manifest.json"
chmod 600 "$OUT/$NAME.tar.gpg" "$OUT/$NAME.manifest.json"

echo "backup: wrote $OUT/$NAME.tar.gpg ($(stat -c %s "$OUT/$NAME.tar.gpg") bytes) in $((SECONDS - started)) s"
echo "backup: manifest $OUT/$NAME.manifest.json"
