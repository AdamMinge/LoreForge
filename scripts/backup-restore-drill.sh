#!/usr/bin/env bash
# P0-08 backup/restore drill (REL-07, ADR-0011). Prints PASS/FAIL lines and timings.
#   1. Stack A: a production-shaped stack, seeded through the API (GM, Ada, Ben, Olga; lore
#      with secrets and history, a targeted publication with an image, rolls, an encounter),
#      plus an orphan asset file standing in for an upload in flight during the backup.
#   2. Record every actor's authorized views and the image bytes; back up; destroy A.
#   3. A wrong passphrase, a damaged archive and a non-clean target are all refused.
#   4. Restore into a clean stack B; old sessions, views, image bytes and the CA root must
#      be identical. Row counts and the Alembic revision are checked by restore.sh itself.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$ROOT/scripts/lib/prod-stack.sh"
DRILL="python3 -I $ROOT/scripts/lib/drill.py"
WORK="$(mktemp -d)"
chmod 700 "$WORK"
B_PROJECT=loreforge-drill-b
B_COMPOSE=()

cleanup() {
  for project in loreforge-drill-a "$B_PROJECT" loreforge-drill-bad1 loreforge-drill-bad2; do
    docker compose -p "$project" -f "$ROOT/infra/compose.prod.yaml" --env-file "$WORK/prod.env" \
      down -v --remove-orphans >/dev/null 2>&1 || true
  done
  [ -n "${PROD_WORK:-}" ] && rm -rf -- "$PROD_WORK"
  rm -rf -- "$WORK"
}
trap cleanup EXIT

failures=0
pass() { echo "PASS  $*"; }
fail() { echo "FAIL  $*"; failures=$((failures + 1)); }
check() { if eval "$2"; then pass "$1"; else fail "$1"; fi; }

# --- 1. stack A, seeded ---------------------------------------------------------------------
t0=$SECONDS
prod_up loreforge-drill-a
cp "$PROD_WORK/prod.env" "$WORK/prod.env"
cp "$PROD_CA" "$WORK/root-a.crt"
printf '%s\n' "$PROD_GM_PASSWORD" > "$WORK/gm-password"
python3 -c 'import secrets; print(secrets.token_urlsafe(32))' > "$WORK/passphrase"
chmod 600 "$WORK/gm-password" "$WORK/passphrase"
A_COMPOSE=("${PROD_COMPOSE[@]}")
$DRILL seed "$PROD_ORIGIN" "$PROD_CA" gm@example.test "$WORK/gm-password" "$WORK/state.json"
campaign="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["campaign_a"])' "$WORK/state.json")"
"${A_COMPOSE[@]}" exec -T api sh -c \
  "printf 'never committed' > /var/lib/loreforge/assets/$campaign/00000000-0000-4000-8000-000000000000"
$DRILL views "$PROD_ORIGIN" "$PROD_CA" "$WORK/state.json" "$WORK/views-before.json"
key_a="$("${A_COMPOSE[@]}" exec -T proxy sha256sum /data/caddy/pki/authorities/local/root.key | cut -d' ' -f1)"
echo "      stack A up and seeded in $((SECONDS - t0)) s"

# --- 2. back up, then destroy A ---------------------------------------------------------------
t1=$SECONDS
"$ROOT/scripts/backup.sh" loreforge-drill-a "$WORK/prod.env" "$WORK/out" --passphrase-file "$WORK/passphrase"
backup_seconds=$((SECONDS - t1))
archive="$(ls "$WORK"/out/*.tar.gpg)"
check "backup wrote exactly one archive and its manifest" \
  '[ "$(ls -A "$WORK/out" | wc -l)" = 2 ] && [ -f "${archive%.tar.gpg}.manifest.json" ]'
check "backup files are mode 600" \
  '[ -z "$(find "$WORK/out" -type f ! -perm 600)" ]'
check "no plaintext staging directory is left" '[ -z "$(find "$WORK/out" -name ".staging-*")" ]'
check "no dump is left inside the database container" \
  '[ -z "$("${A_COMPOSE[@]}" exec -T db sh -c "ls /tmp/loreforge-backup-* 2>/dev/null")" ]'
check "the archive is OpenPGP-encrypted (no plaintext markers)" \
  '! grep -qaF -e DRILL-GM-SECRET -e PGDMP -e "Mill sketch" "$archive"'
leaked=0
for secret in "$PROD_GM_PASSWORD" "$PROD_DB_PASSWORD" "$(cat "$WORK/passphrase")"; do
  grep -qaF -- "$secret" "$archive" "${archive%.tar.gpg}.manifest.json" && leaked=$((leaked + 1))
done
check "no password or passphrase in the archive or manifest ($leaked)" '[ "$leaked" = 0 ]'
check "the manifest lists config keys, not values" \
  'grep -q "\"POSTGRES_PASSWORD\"" "${archive%.tar.gpg}.manifest.json"'
"${A_COMPOSE[@]}" down -v --remove-orphans >/dev/null 2>&1
check "stack A destroyed (containers and volumes)" \
  '[ -z "$(docker volume ls -q --filter label=com.docker.compose.project=loreforge-drill-a)" ]'

# --- 3. refusals --------------------------------------------------------------------------
printf 'not-the-passphrase\n' > "$WORK/wrong"
chmod 600 "$WORK/wrong"
check "a wrong passphrase is refused before anything is created" \
  '! "$ROOT/scripts/restore.sh" "$archive" loreforge-drill-bad1 "$WORK/prod.env" --passphrase-file "$WORK/wrong" 2>"$WORK/r1.log" &&
   grep -q "cannot decrypt" "$WORK/r1.log" &&
   [ -z "$(docker volume ls -q --filter label=com.docker.compose.project=loreforge-drill-bad1)" ]'
cp "$archive" "$WORK/damaged.tar.gpg"
python3 - "$WORK/damaged.tar.gpg" <<'PY'
import sys
path = sys.argv[1]
data = bytearray(open(path, "rb").read())
data[len(data) // 2] ^= 0x01  # one bit in the middle of the ciphertext
open(path, "wb").write(bytes(data))
PY
check "a damaged archive is refused" \
  '! "$ROOT/scripts/restore.sh" "$WORK/damaged.tar.gpg" loreforge-drill-bad2 "$WORK/prod.env" --passphrase-file "$WORK/passphrase" 2>"$WORK/r2.log" &&
   grep -q "cannot decrypt" "$WORK/r2.log"'

# --- 4. restore into a clean stack B --------------------------------------------------------
t2=$SECONDS
if ! "$ROOT/scripts/restore.sh" "$archive" "$B_PROJECT" "$WORK/prod.env" \
  --passphrase-file "$WORK/passphrase" > "$WORK/restore.log" 2>&1; then
  cat "$WORK/restore.log"
  fail "the restore into a clean project failed"
  echo "drill: $failures check(s) failed"
  exit 1
fi
cat "$WORK/restore.log"
restore_seconds=$((SECONDS - t2))
B_COMPOSE=(docker compose -p "$B_PROJECT" -f "$ROOT/infra/compose.prod.yaml" --env-file "$WORK/prod.env")
check "restore checked row counts and the Alembic revision" \
  'grep -q "revision and row counts match the manifest" "$WORK/restore.log"'
check "every asset row has its file (SHA-256) and the in-flight orphan is reported" \
  'grep -q "1/1 assets verified by SHA-256; 1 orphan" "$WORK/restore.log"'
"${B_COMPOSE[@]}" cp proxy:/data/caddy/pki/authorities/local/root.crt "$WORK/root-b.crt" >/dev/null 2>&1
key_b="$("${B_COMPOSE[@]}" exec -T proxy sha256sum /data/caddy/pki/authorities/local/root.key | cut -d' ' -f1)"
check "the CA root certificate and key are identical (players need no new trust step)" \
  'cmp -s "$WORK/root-a.crt" "$WORK/root-b.crt" && [ "$key_a" = "$key_b" ]'
$DRILL views "$PROD_ORIGIN" "$WORK/root-a.crt" "$WORK/state.json" "$WORK/views-after.json"
$DRILL compare "$WORK/views-before.json" "$WORK/views-after.json" > "$WORK/compare.log" || true
cat "$WORK/compare.log"
grep -q '^FAIL' "$WORK/compare.log" && failures=$((failures + 1))
sessions="$(python3 -I - "$WORK/views-after.json" <<'PY'
import json, sys
views = json.load(open(sys.argv[1]))
print(sum(1 for key, view in views.items() if key.endswith(" GET /me") and view["status"] == 200))
PY
)"
check "old sessions of all 4 actors still work after the restore ($sessions)" '[ "$sessions" = 4 ]'
targeting="$(python3 -I - "$WORK/views-after.json" <<'PY'
import json, sys
views = json.load(open(sys.argv[1]))
gm = [v["sha256"] for k, v in views.items() if k.startswith("GM BYTES") and v["status"] == 200]
ada = [v["sha256"] for k, v in views.items() if k.startswith("Ada BYTES") and v["status"] == 200]
ben = [v for k, v in views.items() if k.startswith(("Ben BYTES", "Olga BYTES")) and v["status"] == 200]
print("ok" if gm and ada and set(ada) == set(gm) and not ben else f"gm={gm} ada={ada} others={ben}")
PY
)"
check "after restore Ada still gets the targeted image, byte-identical; Ben and Olga get nothing ($targeting)" \
  '[ "$targeting" = ok ]'
check "a second restore into the now non-empty project is refused" \
  '! "$ROOT/scripts/restore.sh" "$archive" "$B_PROJECT" "$WORK/prod.env" --passphrase-file "$WORK/passphrase" 2>"$WORK/r3.log" &&
   grep -q "already has containers or volumes" "$WORK/r3.log"'
check "stack B still serves after the refused restore" \
  '[ "$(prod_curl -o /dev/null -w "%{http_code}" "$PROD_ORIGIN/api/v1/health")" = 200 ]'

echo "----"
echo "TIMING backup ${backup_seconds} s; restore ${restore_seconds} s (decrypt, verify, database, volumes, start, checks)"
echo "SIZE archive $(stat -c %s "$archive") bytes"
[ "$failures" -eq 0 ] && echo "drill: all checks passed" || echo "drill: $failures check(s) failed"
exit "$failures"
