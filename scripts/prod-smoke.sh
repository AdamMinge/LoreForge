#!/usr/bin/env bash
# ADR-0002 validation (P0-07 T3): bring up a disposable production-shaped stack on
# https://loreforge.test:28443 (127.0.0.1 only) and check the deployment properties.
# Prints one PASS/FAIL line per check; exits non-zero if any check fails.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/prod-stack.sh"
trap prod_down EXIT
prod_up loreforge-prodsmoke

failures=0
pass() { echo "PASS  $*"; }
fail() { echo "FAIL  $*"; failures=$((failures + 1)); }
expect() {  # expect "<description>" <actual> <expected>
  if [ "$2" = "$3" ]; then pass "$1 ($2)"; else fail "$1: got '$2', expected '$3'"; fi
}
status_of() { prod_curl -o /dev/null -w '%{http_code}' "$@"; }

# 1. TLS: the chain verifies against the internal CA root (curl fails otherwise).
expect "HTTPS page verified against the internal CA" "$(status_of "$PROD_ORIGIN/")" 200
prod_curl "$PROD_ORIGIN/" | grep -q '<div id="root">' && pass "static web build served" ||
  fail "static web build missing"
if curl -sS -o /dev/null --resolve "$PROD_HOST:$PROD_HTTPS_PORT:127.0.0.1" "$PROD_ORIGIN/" 2>/dev/null; then
  fail "the certificate was accepted without trusting the CA"
else
  pass "without the CA root the certificate is refused (players need the one-time trust step)"
fi
issuer="$(echo | openssl s_client -connect 127.0.0.1:$PROD_HTTPS_PORT -servername $PROD_HOST 2>/dev/null |
  openssl x509 -noout -issuer -ext subjectAltName 2>/dev/null | tr '\n' ' ')"
echo "      certificate: $issuer"
if prod_curl -o /dev/null --tls-max 1.1 "$PROD_ORIGIN/" 2>/dev/null; then
  fail "TLS 1.1 was accepted"
else
  pass "TLS 1.1 and older are refused"
fi

# 2. Plain HTTP only redirects.
redirect="$(prod_curl -o /dev/null -w '%{http_code} %{redirect_url}' "http://$PROD_HOST:$PROD_HTTP_PORT/api/v1/health")"
expect "HTTP redirects to HTTPS" "$redirect" "308 $PROD_ORIGIN/api/v1/health"
expect "HTTP serves nothing else" "$(status_of "http://$PROD_HOST:$PROD_HTTP_PORT/api/v1/auth/me")" 308

# 3. Security headers.
headers="$(prod_curl -D - -o /dev/null "$PROD_ORIGIN/")"
for header in "strict-transport-security: max-age=31536000" "x-content-type-options: nosniff" \
  "referrer-policy: no-referrer" "frame-ancestors 'none'"; do
  echo "$headers" | tr 'A-Z' 'a-z' | grep -qF "$header" && pass "header: $header" || fail "header missing: $header"
done
echo "$headers" | grep -qi '^server:' && fail "Server header disclosed" || pass "no Server header"
cache_of() { prod_curl -D - -o /dev/null "$1" | tr 'A-Z' 'a-z' | grep '^cache-control:' | tr -d '\r'; }
expect "the app shell is revalidated" "$(cache_of "$PROD_ORIGIN/")" "cache-control: no-cache"
asset="$(prod_curl "$PROD_ORIGIN/" | grep -oE '/assets/[^"]+\.js' | head -1)"
expect "hashed assets are cached ($asset)" "$(cache_of "$PROD_ORIGIN$asset")" \
  "cache-control: public, max-age=31536000, immutable"
expect "no HTTP/3 advertised" "$(echo "$headers" | grep -ci '^alt-svc:')" 0

# 4. Public routing: health yes; readiness, docs and schema no; deep links fall back.
expect "health is public" "$(status_of "$PROD_ORIGIN/api/v1/health")" 200
expect "readiness is not public" "$(status_of "$PROD_ORIGIN/api/v1/ready")" 404
expect "API docs are not public" "$(status_of "$PROD_ORIGIN/api/v1/docs")" 404
expect "OpenAPI schema is not public" "$(status_of "$PROD_ORIGIN/api/v1/openapi.json")" 404
expect "SPA deep link serves the app" "$(status_of "$PROD_ORIGIN/some/deep/link")" 200

# 5. Session cookie flags on a real login through the proxy.
login_headers="$(prod_curl -D - -o "$PROD_WORK/login.json" -H "Origin: $PROD_ORIGIN" -H 'Content-Type: application/json' \
  --data "{\"email\":\"gm@example.test\",\"password\":\"$PROD_GM_PASSWORD\"}" "$PROD_ORIGIN/api/v1/auth/login")"
cookie_line="$(echo "$login_headers" | grep -i '^set-cookie:' | head -1)"
for flag in Secure HttpOnly SameSite; do
  echo "$cookie_line" | grep -qi "$flag" && pass "session cookie has $flag" || fail "session cookie lacks $flag"
done
session_value="$(echo "$cookie_line" | sed -E 's/^[^=]*=([^;]*).*/\1/' | tr -d '\r')"
csrf_value="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["csrf_token"])' "$PROD_WORK/login.json")"
expect "an authenticated request with the session and CSRF token" "$(status_of \
  -H "Cookie: $(echo "$cookie_line" | sed -E 's/^[^:]*: *([^;]*).*/\1/' | tr -d '\r')" -H "X-Csrf-Token: $csrf_value" "$PROD_ORIGIN/api/v1/me")" 200
expect "cross-origin login is refused" "$(status_of -H 'Origin: https://evil.example' \
  -H 'Content-Type: application/json' --data '{"email":"gm@example.test","password":"x"}' \
  "$PROD_ORIGIN/api/v1/auth/login")" 403

# 6. A forged X-Forwarded-For cannot evade the per-client login limit (30 per 15 min):
#    Caddy replaces the header and the API trusts only the proxy's address.
last=""
for n in $(seq 1 31); do
  last="$(status_of -H "Origin: $PROD_ORIGIN" -H 'Content-Type: application/json' \
    -H "X-Forwarded-For: 198.51.100.$n" -H "Forwarded: for=198.51.100.$n" \
    --data "{\"email\":\"nobody$n@example.test\",\"password\":\"wrong-password-$n\"}" \
    "$PROD_ORIGIN/api/v1/auth/login")"
done
expect "31st failed login with forged forwarding headers is limited" "$last" 429

# 7. Request body limit at the proxy.
expect "13 MB body refused by the proxy" "$(head -c 13000000 /dev/zero | status_of -H "Origin: $PROD_ORIGIN" \
  -H 'Content-Type: application/octet-stream' --data-binary @- "$PROD_ORIGIN/api/v1/auth/login")" 413

# 8. Exposure: only the proxy publishes ports, only on 127.0.0.1; the proxy cannot reach
#    the database network.
published="$("${PROD_COMPOSE[@]}" ps --format json | python3 -c '
import json, sys
rows = [json.loads(line) for line in sys.stdin if line.strip()]
print(" ".join(sorted({r["Service"] for r in rows for p in r.get("Publishers") or [] if p.get("PublishedPort")})) + " ")')"
expect "services publishing ports" "$published" "proxy "
listeners="$(ss -ltn | awk '{print $4}' | grep -E ":($PROD_HTTPS_PORT|$PROD_HTTP_PORT)\$" | sort | tr '\n' ' ')"
expect "host listeners" "$listeners" "127.0.0.1:$PROD_HTTP_PORT 127.0.0.1:$PROD_HTTPS_PORT "
if ! "${PROD_COMPOSE[@]}" exec -T proxy sh -c 'nc -z -w 2 api 8000' >/dev/null 2>&1; then
  fail "control: the proxy cannot reach the API with nc, so the next check would prove nothing"
elif "${PROD_COMPOSE[@]}" exec -T proxy sh -c 'nc -z -w 2 db 5432' >/dev/null 2>&1; then
  fail "the proxy can reach PostgreSQL"
else
  pass "the proxy cannot reach PostgreSQL (separate internal network)"
fi

# 8b. The proxy runs unprivileged on a read-only root; only it can reach outside networks.
proxy_id="$("${PROD_COMPOSE[@]}" ps -q proxy)"
api_id="$("${PROD_COMPOSE[@]}" ps -q api)"
proxy_uid="$("${PROD_COMPOSE[@]}" exec -T proxy id -u | tr -d '\r')"
[ -n "$proxy_uid" ] && [ "$proxy_uid" != 0 ] && pass "proxy runs as uid $proxy_uid (not root)" ||
  fail "proxy runs as root"
expect "proxy root filesystem read-only" "$(docker inspect -f '{{.HostConfig.ReadonlyRootfs}}' "$proxy_id")" true
expect "proxy added capabilities" "$(docker inspect -f '{{.HostConfig.CapAdd}}' "$proxy_id")" "[]"
open_nets=""
for net in $(docker inspect -f '{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}' "$api_id"); do
  [ "$(docker network inspect -f '{{.Internal}}' "$net")" = true ] || open_nets="$open_nets$net "
done
expect "API networks with a route out" "${open_nets:-none}" none

# 8c. While the API is down, the proxy's error log keeps request secrets out.
"${PROD_COMPOSE[@]}" stop api >/dev/null 2>&1
expect "proxy answers 502 while the API is stopped" "$(status_of \
  -H 'X-Csrf-Token: SMOKE-CSRF-CANARY' -H 'Cookie: lf_session=SMOKE-COOKIE-CANARY' \
  "$PROD_ORIGIN/api/v1/health?token=SMOKE-UPSTREAM-QUERY")" 502
"${PROD_COMPOSE[@]}" start api >/dev/null 2>&1
for _ in $(seq 1 60); do
  [ "$(status_of "$PROD_ORIGIN/api/v1/health")" = 200 ] && break
  sleep 1
done
expect "API back after restart" "$(status_of "$PROD_ORIGIN/api/v1/health")" 200
"${PROD_COMPOSE[@]}" logs --no-color proxy > "$PROD_WORK/proxy.txt" 2>&1
grep -q '"status":502' "$PROD_WORK/proxy.txt" && pass "control: the proxy logged the failed request" ||
  fail "control: no proxy error line for the 502, so the leak check below proves nothing"

# 9. The worker is running.
expect "worker state" "$("${PROD_COMPOSE[@]}" ps --format '{{.State}}' worker)" running
"${PROD_COMPOSE[@]}" logs --no-color worker | grep -q ai_worker_started && pass "worker started" ||
  fail "worker did not log its start"

# 10. Log hygiene across every service: no password, session token or query secret.
prod_curl -o /dev/null "$PROD_ORIGIN/api/v1/health?token=SMOKE-QUERY-SECRET" || true
prod_curl -o /dev/null "$PROD_ORIGIN/api/v1/nowhere/SMOKE-PATH-SECRET" || true
"${PROD_COMPOSE[@]}" logs --no-color > "$PROD_WORK/logs.txt" 2>&1
leaks=0
for secret in "$PROD_GM_PASSWORD" "$PROD_DB_PASSWORD" "$session_value" "$csrf_value" SMOKE-QUERY-SECRET \
  SMOKE-PATH-SECRET SMOKE-CSRF-CANARY SMOKE-COOKIE-CANARY SMOKE-UPSTREAM-QUERY; do
  [ -n "$secret" ] && grep -qF -- "$secret" "$PROD_WORK/logs.txt" && leaks=$((leaks + 1))
done
expect "secrets found in $(wc -l < "$PROD_WORK/logs.txt") log lines" "$leaks" 0
grep -q 'route=/health status=200' "$PROD_WORK/logs.txt" && pass "API access log by route template" ||
  fail "API access log line missing"

echo "----"
[ "$failures" -eq 0 ] && echo "prod-smoke: all checks passed" || echo "prod-smoke: $failures check(s) failed"
exit "$failures"
