# ADR-0002: Server deployment and HTTPS plan

- **Date:** 2026-12-06
- **Status:** **Proposed.** This is a plan, not a validated decision. P0-07 validates it (remote HTTPS access from two browser profiles), and it must not be treated as accepted before then.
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
