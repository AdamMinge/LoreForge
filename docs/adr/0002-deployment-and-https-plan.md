# ADR-0002: Server deployment and HTTPS plan

- **Date:** 2026-12-06
- **Status:** **Accepted for Phase 0 with option A as the default** (validated in P0-07; see "Validation results"). The remote-access model itself (open decision #1: option A or B, and the hostname) is still the GM's decision. Option B is documented, not validated.
- **Requirements / decisions:** WEB-011, WEB-001, WEB-010; 02-architecture "Deployment" and "Identity and authorization"; roadmap P0-01 ("HTTPS plan") and P0-07

## Context

Players connect from their own browsers to a server the GM self-hosts. The specification requires HTTPS for remote access, secure HttpOnly cookies, CSRF protection, and that PostgreSQL, worker endpoints and dev servers are never exposed. The remote-access model (trusted private network vs. public domain) is an **open GM decision**.

## Proposed design

```text
Player/GM browsers ──HTTPS──▶ reverse proxy (only service bound to a non-loopback interface)
                                 ├── /          → static production build of apps/web
                                 └── /api/...   → uvicorn (internal network only)
                                                    └── PostgreSQL (internal network only, no host port)
```

1. **Single origin.** The proxy serves the built web app and `/api` from the same origin. No CORS is needed, cookies can use `SameSite=Lax` or `Strict` together with `Secure` and `HttpOnly`, and CSRF defenses (P0-02) can rely on Origin checks plus a token.
2. **Reverse proxy candidate: Caddy.** It handles automatic TLS (ACME), has an internal CA for private networks and a small config. Alternatives: Traefik (label-driven, more moving parts) or nginx + certbot (more manual). The choice is confirmed in P0-07.
3. **Certificate path depends on the remote-access model (open decision):**
   - *A. Private overlay network* (e.g. WireGuard/Tailscale) or LAN with an internal CA. Nothing is publicly exposed. Each player device must trust the CA root, or the overlay's certificate feature is used.
   - *B. Public DNS name with ACME (Let's Encrypt).* Requires inbound 80/443 and a router/firewall config. The exposed surface is the proxy only.
4. **Proxy trust.** uvicorn runs with `--proxy-headers --forwarded-allow-ips=<proxy address>` only, so client-supplied `X-Forwarded-*` from elsewhere is ignored. The API is never published on a host port in production.
5. **Operator endpoints.** Only `/api/v1/health` (liveness) may be routed publicly. `/api/v1/ready` discloses coarse migration state, so it stays reachable only on the internal network or host. (Added after the P0-01 review.)
6. **Hardening at the proxy:** HSTS once HTTPS is verified, request body size limits aligned with upload limits, timeouts, no directory listing, and no static route to private assets (assets are served only through authorized API routes).
7. **Configuration separation.** `LOREFORGE_ENVIRONMENT=production` disables the OpenAPI/docs routes. Production secrets come from a server-side env file or secret mechanism with restricted permissions, never from version control.
8. **Development (current, P0-01).** Plain HTTP bound to `127.0.0.1` only (API and Vite dev server). It is not reachable from other devices and is not suitable for real players.

## Validation planned (P0-07)

- Two desktop browser profiles/devices reach the app over HTTPS without certificate warnings (after any CA trust step), and every request fails over plain HTTP or redirects to HTTPS.
- Cookie flags observed in browser devtools: `Secure`, `HttpOnly`, `SameSite`.
- `docker compose ps` and a port scan from another host: only the proxy port is reachable; PostgreSQL and the API are not.
- A forged `X-Forwarded-For` from a client is not trusted.
- Proxy and API logs contain no cookies, passwords or tokens.

## Open decisions (need GM input)

- Remote-access model (A or B) and hostname.
- Host machine and its uptime expectations, which feed the backup/RPO discussion in P0-08.

## Validation results (P0-07, 2026-12-07)

The design above was built as `infra/compose.prod.yaml` and `infra/proxy/Caddyfile`, with Caddy 2.10 confirmed as the proxy. `scripts/prod-smoke.sh` validates it on a disposable stack (`https://loreforge.test:28443`). [evidence/P0-07.md](../progress/evidence/P0-07.md) has the details.

| Planned check | Result |
|---|---|
| Two desktop browser profiles over HTTPS with no certificate warnings after the CA trust step | `scripts/e2e.sh --https`: all 5 journeys pass. Chrome trusts the CA through its NSS database; no certificate errors are ignored. Without the root, the certificate is refused. |
| Plain HTTP fails or redirects | `308` to `https://…:28443` for every path. TLS 1.1 and older are refused. |
| Cookie flags | `__Host-lf_session`: `Secure`, `HttpOnly`, `SameSite=Lax`, observed in curl and in the browser. |
| Only the proxy is reachable | Only `proxy` publishes ports, on `127.0.0.1` only. The API and PostgreSQL have no host port. The proxy cannot reach PostgreSQL (internal network; positive control: it can reach the API). |
| A forged `X-Forwarded-For` is not trusted | 31 failed logins, each with a different forged `X-Forwarded-For`/`Forwarded`, still hit the per-client limit. Mutation check: with forwarding trusted everywhere, the check fails. |
| No cookies, passwords or tokens in logs | No GM or DB password, session token, CSRF token, query-string secret or path secret appears in any service log. This includes Caddy's error lines while the API is stopped, checked with query, cookie and `X-Csrf-Token` canaries. Mutation check: without the log filter, 2 canaries leak. |

Deviations from the plan:
- **Plain HTTP.** A plain-HTTP site block redirects to the configured HTTPS port, because Caddy's automatic redirect drops a non-standard port.
- **Forwarding trust.** The proxy has a fixed address in the edge subnet; other containers get addresses from a separate dynamic range.
- **Hardening.**
  - Every container runs with `no-new-privileges` and `cap_drop: ALL`; the API, worker, migration job and proxy have read-only root filesystems.
  - Caddy runs as uid 10001 on unprivileged ports 8443/8080. Compose maps the host ports to them, and the image removes the binary's `cap_net_bind_service` file capability.
  - HTTP/3 is off, since no UDP port is published.
- **Networks.**
  - `edge` (proxy↔API) is internal, like `backend`.
  - Only the proxy also joins `public`, the one network with a route out, which it needs for its published ports.
- **Caching.** The app shell is served with `Cache-Control: no-cache`, so a deployment reaches players on their next load. Hashed `/assets/*` files are `immutable` for a year.
