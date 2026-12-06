# ADR-0003: Authentication, sessions and CSRF defence

- **Date:** 2026-12-06
- **Status:** Accepted for Phase 0 (validated by P0-02 tests; to be frozen at the Phase 0 exit gate). HTTPS-dependent parts are re-validated in P0-07.
- **Requirements / decisions:** WEB-003, WEB-004, WEB-005; 02-architecture "Identity and authorization"; 10-acceptance SEC-01, SEC-07, SEC-10; roadmap P0-02

## Context

Loreforge has invite-only individual accounts (one GM owner and invited players) using browsers against one self-hosted server. The specification asks for:
- server-side sessions in secure HttpOnly cookies
- CSRF protection and an appropriate SameSite policy
- expiry, logout and rotation
- proven password hashing
- an owner bootstrap without default credentials
- rate-limited login and invitation redemption
- no account enumeration

## Decision

| Concern | Decision |
|---|---|
| Password hashing | Argon2id via `argon2-cffi` 25.1 with the library defaults. Hashes are upgraded on login if the parameters change. Passwords must be 12–1024 characters; the upper bound caps hashing cost per request. A low-cost `test_fast` profile exists for automated tests and is **refused when `environment=production`**. |
| Session | 256-bit random token (`secrets.token_urlsafe(32)`) in a cookie with `HttpOnly; SameSite=Lax; Path=/; Max-Age=<absolute lifetime>` and no `Domain`. With `Secure` (the default; production refuses `LOREFORGE_COOKIE_SECURE=false`) the cookie is named `__Host-lf_session`, so browsers keep it host-only and a sibling subdomain cannot set or overwrite it. Local plain-HTTP development uses `lf_session`. The database stores only `SHA-256(token)`. |
| Expiry | Absolute 7 days (`session_absolute_hours`), idle 24 h (`session_idle_minutes`). `last_seen_at` is refreshed at most once a minute, **after** the CSRF check passes, in its own short transaction: session lookup is read-only and never commits or flushes the request's pending work. A session is invalid when it is revoked, expired, idle or belongs to a disabled account. |
| Rotation / fixation | Login always issues a new token and revokes the session cookie the browser presented. Tokens are never accepted from anywhere except a server-issued cookie. |
| Logout | Revokes the session row server-side (the old cookie is useless afterwards) and clears the cookie. |
| CSRF layer 1 (all unsafe methods) | App-wide dependency: `POST/PUT/PATCH/DELETE` must carry an `Origin` header listed in `LOREFORGE_ALLOWED_ORIGINS` (JSON list). A missing, foreign or `null` origin gets 403 `origin_rejected`. This also covers the pre-session endpoints, login and redemption. |
| CSRF layer 2 (authenticated unsafe requests) | An `X-CSRF-Token` header must match the session's token. The token is `HMAC-SHA256(key=session token, "loreforge-csrf-v1")`, so `GET /me` can return it again after a page reload, and the database stores only its SHA-256. A mismatch returns 403 `csrf_token_invalid`. |
| CSRF coverage guard | `test_every_unsafe_route_is_session_checked_or_explicitly_public` walks the effective route table and fails if any unsafe route neither resolves the session (`get_optional_actor`) nor appears on the explicit public allowlist (only `/auth/login`). A mutation check confirmed the test fails when the allowlist is wrong. |
| Throttling | In-process sliding windows with an atomic `acquire` (check and record under one lock, **before** the password is verified), so parallel requests cannot exceed a budget. A successful login refunds its slots; only failures count. Login failure budgets per 15 min: **5 per (e-mail, client IP)**, 50 per e-mail across all clients, 30 per client IP. Invitation redemption: 10 attempts per 15 min per IP. Exceeding a limit returns 429 `rate_limited`, and unknown e-mails are throttled identically. |
| Enumeration | Login answers `invalid_credentials` for both an unknown e-mail and a wrong password, and verifies against a dummy hash for unknown e-mails to equalise timing. Redemption validates the invitation **before** looking at the e-mail, so only the holder of a valid invitation can learn that an e-mail is registered (`account_exists`). |
| Owner bootstrap | `python -m loreforge_api.identity.cli bootstrap-owner --email … --display-name … --workspace-name … [--password-stdin]`. The password comes from stdin or a prompt, never from argv. The command refuses if any workspace exists (exit 1) and on invalid input (exit 2), and never echoes the password. |
| Identity | Derived only from the session. Request bodies are allowlisted (`extra="forbid"`), so fields like `account_id`, `role` or `owner_account_id` are rejected with 422. |

## Options considered

- **JWT/stateless tokens** were rejected: revocation and "effective on the next request" would need a server lookup anyway, and they complicate logout.
- **A double-submit cookie for CSRF** was rejected: it needs a JS-readable cookie. The HMAC-derived token plus the Origin check gives a synchronizer token without storing the raw value.
- **SameSite=Strict** was rejected: invitation links opened from e-mail or chat clients would arrive without the cookie, which breaks "sign in, then open the invitation". Lax plus the Origin check plus the token covers CSRF for unsafe methods.
- **A DB- or Redis-backed rate limiter** was deferred. The in-process limiter is adequate for one API process, and the spec avoids extra infrastructure until it is needed.
- **passlib/pwdlib** were not needed. `argon2-cffi` is the maintained reference binding.

## Consequences and known limitations

- **Lockout trade-off.** Keying the strict budget by (e-mail, client) means a stranger's failed guesses do not lock the owner out of their own browser. A distributed attacker can still exhaust the looser 50-per-e-mail budget and cause a temporary (≤ 15 min) lockout for that e-mail; we accept this over unlimited distributed guessing. Each failed attempt is audited as `auth.login_failed` with the targeted account ID when the e-mail exists (never the e-mail itself).
- **Client IP behind proxies.** Until P0-07 configures trusted proxy headers, every request through the Vite dev proxy (and later the HTTPS proxy) shares one client IP. The per-IP limits then act globally; in particular, invitation redemption is limited to 10 per 15 min for everyone. Per-e-mail login limits are unaffected. **P0-07 must configure `--forwarded-allow-ips`** and re-test.
- The limiter state is per process and is lost on restart.
- Disabling an account takes effect on the next request (sessions are checked against `account.status`). There is no UI for it yet.
- Account recovery, password change, MFA and passkeys are later work (02-architecture).
- The P0-02 mutations do not carry operation IDs yet. P0-04 introduces the idempotency contract and retrofits these endpoints.

## Validation

See [evidence/P0-02.md](../progress/evidence/P0-02.md): `tests/test_auth.py` (32 tests, including a 20-way concurrent login burst, cross-client lockout and a read-only session lookup), `tests/test_throttle.py`, the CSRF and redeem tests in `tests/test_campaign_access.py`, and the Playwright journey `e2e/tests/p0-02-access.spec.ts`, which checks cookie flags as seen by Chrome and a real-browser CSRF rejection.
