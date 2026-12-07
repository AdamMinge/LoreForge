#!/usr/bin/env bash
# P0-08 backup/restore drill (REL-07, ADR-0011). Prints PASS/FAIL lines and timings.
#   1. Stack A: a production-shaped stack, seeded through the API (GM; Ada and Ben; Olga
#      from another campaign; Cyd, whose membership was revoked; lore with secrets and
#      history; a targeted publication with an image; rolls; an encounter).
#   2. A backup whose pg_dump dies must fail, leaving nothing behind.
#   3. Back up while uploads are being written; check the archive; destroy A.
#   4. Refusals: wrong passphrase; damaged archive; a re-encrypted archive whose files
#      differ from the manifest; a consistent archive missing an image (must fail before
#      anything serves).
#   5. Restore into a clean stack B: old sessions, authorized views (revocation included),
#      image bytes and the CA root are identical; restoring next to a running stack, or
#      into a non-clean project, is refused.
#   6. Forward migration: a backup taken one schema revision back restores and migrates.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$ROOT/scripts/lib/prod-stack.sh"
DRILL="python3 -I $ROOT/scripts/lib/drill.py"
WORK="$(mktemp -d)"
chmod 700 "$WORK"
mkdir -m 700 "$WORK/gnupg"
STACK_DIRS=()

dc() {  # dc <project> <env-file> <compose args...>
  local project="$1" env="$2"
  shift 2
  docker compose -p "$project" -f "$ROOT/infra/compose.prod.yaml" --env-file "$env" "$@"
}
psql_in() {  # psql_in <project> <env-file> <sql>
  dc "$1" "$2" exec -T db sh -c 'psql -X -q -At -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "$0"' "$3"
}
nothing_of() {  # true when a compose project has no containers and no volumes
  [ -z "$(docker ps -aq --filter "label=com.docker.compose.project=$1")$(docker volume ls -q \
    --filter "label=com.docker.compose.project=$1")" ]
}
cleanup() {
  for project in a b bad1 bad2 bad3 bad4 bad5; do
    dc "loreforge-drill-$project" "$WORK/prod.env" down -v --remove-orphans >/dev/null 2>&1 || true
  done
  for project in c d; do
    dc "loreforge-drill-$project" "$WORK/c.env" down -v --remove-orphans >/dev/null 2>&1 || true
  done
  for dir in "${STACK_DIRS[@]}"; do rm -rf -- "$dir"; done
  rm -rf -- "$WORK"
}
trap cleanup EXIT

failures=0
pass() { echo "PASS  $*"; }
fail() { echo "FAIL  $*"; failures=$((failures + 1)); }
check() { if eval "$2"; then pass "$1"; else fail "$1"; fi; }
gpg_() { GNUPGHOME="$WORK/gnupg" gpg --batch --quiet --pinentry-mode loopback --passphrase-file "$WORK/passphrase" "$@"; }
reseal() {  # reseal <out> <python code editing argv[1]=backup dir, argv[2]=state.json>
  local dir
  dir="$(mktemp -d "$WORK/reseal.XXXXXX")"
  gpg_ --decrypt "$archive" | tar -C "$dir" -xf -
  python3 -I - "$dir/backup" "$WORK/state.json" <<< "$2"
  tar -C "$dir" -cf - backup | gpg_ --symmetric --cipher-algo AES256 --output "$1"
  rm -rf -- "$dir"
}
A=loreforge-drill-a
B=loreforge-drill-b

# --- 1. stack A, seeded ---------------------------------------------------------------------
t0=$SECONDS
prod_up "$A"
STACK_DIRS+=("$PROD_WORK")
cp "$PROD_WORK/prod.env" "$WORK/prod.env"
cp "$PROD_CA" "$WORK/root-a.crt"
printf '%s\n' "$PROD_GM_PASSWORD" > "$WORK/gm-password"
python3 -c 'import secrets; print(secrets.token_urlsafe(32))' > "$WORK/passphrase"
printf '%s\n' "$PROD_GM_PASSWORD" "$PROD_DB_PASSWORD" "$(cat "$WORK/passphrase")" > "$WORK/secrets"
chmod 600 "$WORK/gm-password" "$WORK/passphrase" "$WORK/secrets"
$DRILL seed "$PROD_ORIGIN" "$PROD_CA" gm@example.test "$WORK/gm-password" "$WORK/state.json"
campaign="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["campaign_a"])' "$WORK/state.json")"
$DRILL views "$PROD_ORIGIN" "$PROD_CA" "$WORK/state.json" "$WORK/views-before.json"
key_a="$(dc "$A" "$WORK/prod.env" exec -T proxy sha256sum /data/caddy/pki/authorities/local/root.key | cut -d' ' -f1)"
echo "      stack A up and seeded in $((SECONDS - t0)) s"

# --- 2. a backup whose pg_dump dies -----------------------------------------------------------
# A bulk table makes the dump take a few seconds; pg_dump's backend is killed mid-COPY,
# which leaves a truncated dump that still looks like a valid archive.
psql_in "$A" "$WORK/prod.env" "CREATE TABLE drill_bulk AS SELECT g AS id, md5(g::text) || md5((g + 1)::text) AS filler FROM generate_series(1, 3000000) AS g" >/dev/null
"$ROOT/scripts/backup.sh" "$A" "$WORK/prod.env" "$WORK/out-failed" --passphrase-file "$WORK/passphrase" \
  > "$WORK/backup-failed.log" 2>&1 &
backup_pid=$!
killed="$(dc "$A" "$WORK/prod.env" exec -T db sh -c 'for i in $(seq 1 600); do
  r="$(psql -X -At -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "$0")"; [ -n "$r" ] && { echo "$r"; exit 0; }
  sleep 0.05; done' "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE application_name = 'pg_dump' AND query LIKE 'COPY public.drill_bulk%'")"
backup_status=0
wait "$backup_pid" || backup_status=$?
psql_in "$A" "$WORK/prod.env" "DROP TABLE drill_bulk" >/dev/null
check "a backup whose pg_dump is killed fails and writes no archive (killed=$killed, exit=$backup_status)" \
  '[ "$killed" = t ] && [ "$backup_status" != 0 ] && [ -z "$(find "$WORK/out-failed" -name "*.tar.gpg" 2>/dev/null)" ]'
check "no dump file is left inside the database container" \
  '[ -z "$(dc "$A" "$WORK/prod.env" exec -T db sh -c "ls /tmp | grep -i dump" || true)" ]'

# --- 3. back up while uploads are written, check the archive, destroy A -----------------------
# AssetStore writes <id>.<hex>.tmp then renames it, exactly as an upload in flight does.
dc "$A" "$WORK/prod.env" exec -T api python - > "$WORK/writes.log" 2>&1 <<'PY' &
import uuid
from pathlib import Path
from loreforge_api.assets.storage import AssetStore
store, campaign = AssetStore(Path("/var/lib/loreforge/assets")), uuid.UUID(int=1)
for _ in range(300):
    store.write(campaign, uuid.uuid4(), b"x" * 256)
Path("/tmp/writes-ready").touch()
written = 0
while not Path("/tmp/stop-writes").exists():
    store.write(campaign, uuid.uuid4(), b"x" * 256)
    written += 1
print(written)
PY
writer=$!
for _ in $(seq 1 100); do
  dc "$A" "$WORK/prod.env" exec -T api test -f /tmp/writes-ready 2>/dev/null && break
  sleep 0.2
done
t1=$SECONDS
backup_status=0
"$ROOT/scripts/backup.sh" "$A" "$WORK/prod.env" "$WORK/out" --passphrase-file "$WORK/passphrase" \
  > "$WORK/backup.log" 2>&1 || backup_status=$?
backup_seconds=$((SECONDS - t1))
dc "$A" "$WORK/prod.env" exec -T api touch /tmp/stop-writes
wait "$writer" || true
cat "$WORK/backup.log"
check "a backup taken while uploads are written succeeds ($(tail -1 "$WORK/writes.log") files written during it)" \
  '[ "$backup_status" = 0 ]'
[ "$backup_status" = 0 ] || { echo "drill: $failures check(s) failed"; exit 1; }
archive="$(ls "$WORK"/out/*.tar.gpg)"
check "backup wrote exactly one archive and its manifest" \
  '[ "$(ls -A "$WORK/out" | wc -l)" = 2 ] && [ -f "${archive%.tar.gpg}.manifest.json" ]'
check "backup files are mode 600" '[ -z "$(find "$WORK/out" -type f ! -perm 600)" ]'
check "the archive starts with an OpenPGP symmetric-key packet" \
  'python3 -I -c "import sys; sys.exit(open(sys.argv[1], \"rb\").read(1)[0] not in (0x8C, 0xC3))" "$archive"'
check "no plaintext marker in the archive" '! grep -qaF -e DRILL-GM-SECRET -e PGDMP -e "Mill sketch" "$archive"'
check "no password or passphrase in the archive or manifest" \
  '! grep -qaF -f "$WORK/secrets" "$archive" "${archive%.tar.gpg}.manifest.json"'
check "the manifest lists config keys, not values" 'grep -q "\"POSTGRES_PASSWORD\"" "${archive%.tar.gpg}.manifest.json"'
check "no half-written upload (*.tmp) in the archive" \
  '! gpg_ --decrypt "$archive" | tar -xOf - backup/assets.tar | tar -tf - | grep -q "\.tmp$"'
dc "$A" "$WORK/prod.env" down -v --remove-orphans >/dev/null 2>&1
check "stack A destroyed (containers and volumes)" 'nothing_of "$A"'

# --- 4. refusals --------------------------------------------------------------------------
printf 'not-the-passphrase\n' > "$WORK/wrong"
chmod 600 "$WORK/wrong"
check "a wrong passphrase is refused before anything is created" \
  '! "$ROOT/scripts/restore.sh" "$archive" loreforge-drill-bad1 "$WORK/prod.env" --passphrase-file "$WORK/wrong" 2>"$WORK/r1.log" &&
   grep -q "cannot decrypt" "$WORK/r1.log" && nothing_of loreforge-drill-bad1'
cp "$archive" "$WORK/damaged.tar.gpg"
python3 -I - "$WORK/damaged.tar.gpg" <<'PY'
import sys
data = bytearray(open(sys.argv[1], "rb").read())
data[len(data) // 2] ^= 0x01  # one bit in the middle of the ciphertext
open(sys.argv[1], "wb").write(bytes(data))
PY
check "a damaged archive is refused" \
  '! "$ROOT/scripts/restore.sh" "$WORK/damaged.tar.gpg" loreforge-drill-bad2 "$WORK/prod.env" --passphrase-file "$WORK/passphrase" 2>"$WORK/r2.log" &&
   grep -q "cannot decrypt" "$WORK/r2.log" && nothing_of loreforge-drill-bad2'
reseal "$WORK/edited.tar.gpg" '
import sys
from pathlib import Path
dump = Path(sys.argv[1]) / "database.dump"
data = bytearray(dump.read_bytes()); data[-10] ^= 0x01; dump.write_bytes(bytes(data))'
check "a validly encrypted archive whose files differ from the manifest is refused" \
  '! "$ROOT/scripts/restore.sh" "$WORK/edited.tar.gpg" loreforge-drill-bad5 "$WORK/prod.env" --passphrase-file "$WORK/passphrase" 2>"$WORK/r5.log" &&
   grep -q "does not match its manifest" "$WORK/r5.log" && nothing_of loreforge-drill-bad5'
reseal "$WORK/no-image.tar.gpg" '
import hashlib, io, json, sys, tarfile
from pathlib import Path
backup, asset = Path(sys.argv[1]), json.load(open(sys.argv[2]))["asset"]
source = tarfile.open(backup / "assets.tar")
out = io.BytesIO()
with tarfile.open(fileobj=out, mode="w") as target:
    for member in source.getmembers():
        if not member.name.endswith(asset):
            target.addfile(member, source.extractfile(member) if member.isfile() else None)
(backup / "assets.tar").write_bytes(out.getvalue())
manifest = json.loads((backup / "manifest.json").read_text())
manifest["files"]["assets.tar"] = {"bytes": len(out.getvalue()), "sha256": hashlib.sha256(out.getvalue()).hexdigest()}
(backup / "manifest.json").write_text(json.dumps(manifest))'
check "an archive missing an image fails the asset check before anything serves" \
  '! "$ROOT/scripts/restore.sh" "$WORK/no-image.tar.gpg" loreforge-drill-bad3 "$WORK/prod.env" --passphrase-file "$WORK/passphrase" 2>"$WORK/r3.log" &&
   grep -q "asset check failed" "$WORK/r3.log" &&
   [ -z "$(docker ps -q --filter label=com.docker.compose.project=loreforge-drill-bad3 --filter status=running --filter publish=$PROD_HTTPS_PORT)" ] &&
   ! prod_curl -o /dev/null "$PROD_ORIGIN/api/v1/health" 2>/dev/null'
dc loreforge-drill-bad3 "$WORK/prod.env" down -v --remove-orphans >/dev/null 2>&1

# --- 5. restore into a clean stack B --------------------------------------------------------
t2=$SECONDS
if ! "$ROOT/scripts/restore.sh" "$archive" "$B" "$WORK/prod.env" \
  --passphrase-file "$WORK/passphrase" > "$WORK/restore.log" 2>&1; then
  cat "$WORK/restore.log"
  fail "the restore into a clean project failed"
  echo "drill: $failures check(s) failed"
  exit 1
fi
restore_seconds=$((SECONDS - t2))
cat "$WORK/restore.log"
check "restore checked row counts and the Alembic revision" \
  'grep -q "revision and row counts match the manifest" "$WORK/restore.log"'
check "every asset row has its file (SHA-256); files written during the backup are only orphans" \
  'grep -qE "1/1 assets verified by SHA-256; ([3-9][0-9]{2}|[0-9]{4,}) orphan" "$WORK/restore.log"'
check "no half-written upload (*.tmp) in the restored volume" \
  '[ -z "$(dc "$B" "$WORK/prod.env" exec -T api find /var/lib/loreforge/assets -name "*.tmp")" ]'
dc "$B" "$WORK/prod.env" cp proxy:/data/caddy/pki/authorities/local/root.crt "$WORK/root-b.crt" >/dev/null 2>&1
key_b="$(dc "$B" "$WORK/prod.env" exec -T proxy sha256sum /data/caddy/pki/authorities/local/root.key | cut -d' ' -f1)"
check "the CA root certificate and key are identical (players need no new trust step)" \
  'cmp -s "$WORK/root-a.crt" "$WORK/root-b.crt" && [ "$key_a" = "$key_b" ]'
$DRILL views "$PROD_ORIGIN" "$WORK/root-a.crt" "$WORK/state.json" "$WORK/views-after.json"
$DRILL compare "$WORK/views-before.json" "$WORK/views-after.json" > "$WORK/compare.log" || true
cat "$WORK/compare.log"
grep -q '^FAIL' "$WORK/compare.log" && failures=$((failures + 1))
summary="$(python3 -I - "$WORK/views-after.json" "$campaign" <<'PY'
import json, sys
views, campaign = json.load(open(sys.argv[1])), sys.argv[2]
sessions = sum(1 for k, v in views.items() if k.endswith(" GET /me") and v["status"] == 200)
gm = {v["sha256"] for k, v in views.items() if k.startswith("GM BYTES") and v["status"] == 200}
ada = {v["sha256"] for k, v in views.items() if k.startswith("Ada BYTES") and v["status"] == 200}
others = [k for k, v in views.items()
          if k.startswith(("Ben BYTES", "Olga BYTES", "Cyd BYTES")) and v["status"] == 200]
cyd = views[f"Cyd GET /campaigns/{campaign}"]
print(sessions, "ok" if gm and ada == gm and not others else "bad", cyd["status"], cyd.get("code"))
PY
)"
read -r sessions targeting cyd_status cyd_code <<< "$summary"
check "old sessions of all 5 actors still work after the restore ($sessions)" '[ "$sessions" = 5 ]'
check "Ada still gets the targeted image, byte-identical; Ben, Olga and Cyd get nothing ($targeting)" \
  '[ "$targeting" = ok ]'
check "Cyd's revocation survives: her valid session still cannot see the campaign ($cyd_status $cyd_code)" \
  '[ "$cyd_status" = 404 ]'
check "restoring next to a running stack on the same port is refused before anything is created" \
  '! "$ROOT/scripts/restore.sh" "$archive" loreforge-drill-bad4 "$WORK/prod.env" --passphrase-file "$WORK/passphrase" 2>"$WORK/r4.log" &&
   grep -q "already published" "$WORK/r4.log" && nothing_of loreforge-drill-bad4'
check "a second restore into the now non-empty project is refused" \
  '! "$ROOT/scripts/restore.sh" "$archive" "$B" "$WORK/prod.env" --passphrase-file "$WORK/passphrase" 2>"$WORK/r6.log" &&
   grep -q "already has containers or volumes" "$WORK/r6.log"'
check "stack B still serves after the refused restores" \
  '[ "$(prod_curl -o /dev/null -w "%{http_code}" "$PROD_ORIGIN/api/v1/health")" = 200 ]'
dc "$B" "$WORK/prod.env" down -v --remove-orphans >/dev/null 2>&1

# --- 6. an older backup migrates forward ---------------------------------------------------
prod_up loreforge-drill-c
STACK_DIRS+=("$PROD_WORK")
cp "$PROD_WORK/prod.env" "$WORK/c.env"
head_revision="$(psql_in loreforge-drill-c "$WORK/c.env" "SELECT version_num FROM alembic_version")"
dc loreforge-drill-c "$WORK/c.env" run --rm --no-deps migrate alembic -c alembic.ini downgrade -1 >/dev/null 2>&1
old_revision="$(psql_in loreforge-drill-c "$WORK/c.env" "SELECT version_num FROM alembic_version")"
"$ROOT/scripts/backup.sh" loreforge-drill-c "$WORK/c.env" "$WORK/out-c" --passphrase-file "$WORK/passphrase" >/dev/null
dc loreforge-drill-c "$WORK/c.env" down -v --remove-orphans >/dev/null 2>&1
"$ROOT/scripts/restore.sh" "$(ls "$WORK"/out-c/*.tar.gpg)" loreforge-drill-d "$WORK/c.env" \
  --passphrase-file "$WORK/passphrase" > "$WORK/restore-d.log" 2>&1 || cat "$WORK/restore-d.log"
check "a backup at $old_revision restores, compares at its own revision, and migrates to $head_revision" \
  '[ "$old_revision" != "$head_revision" ] &&
   grep -q "revision and row counts match the manifest" "$WORK/restore-d.log" &&
   grep -q "migrated forward from $old_revision to $head_revision" "$WORK/restore-d.log" &&
   [ "$(prod_curl -o /dev/null -w "%{http_code}" "$PROD_ORIGIN/api/v1/health")" = 200 ]'

echo "----"
echo "TIMING backup ${backup_seconds} s (during uploads); restore ${restore_seconds} s (decrypt, verify, database, volumes, migrate, asset check, start)"
echo "SIZE archive $(stat -c %s "$archive") bytes"
[ "$failures" -eq 0 ] && echo "drill: all checks passed" || echo "drill: $failures check(s) failed"
exit "$failures"
