# Runbook: deploy Loreforge with HTTPS (Phase 0, ADR-0002)

This is for the GM who hosts the server. The stack is `infra/compose.prod.yaml`:

| Service | Role |
|---|---|
| Caddy | The proxy. It serves the static web build and `/api` from one HTTPS origin. It is the only service with published ports. |
| `api` | The API. It sits on internal networks only. |
| `worker` | Runs AI jobs. It has no ports. |
| `db` | PostgreSQL, on an internal network with no route out. |
| `migrate` | A one-shot job that applies schema migrations. |

## 1. Configure

```bash
cp infra/.env.prod.example infra/.env.prod   # git-ignored
chmod 600 infra/.env.prod
# Fill in POSTGRES_PASSWORD, LOREFORGE_SITE_ADDRESS and LOREFORGE_PUBLIC_ORIGIN.
# To admit other devices, set LOREFORGE_BIND_ADDRESS to the host's LAN or overlay address.
```

**Remote access is still open decision #1.** The default is **option A**:
- a name on your LAN or private overlay, for example `loreforge.lan` or a Tailscale/WireGuard name;
- Caddy's own certificate authority.

Every player device must resolve that name to the host: through local DNS, the overlay's DNS, or a hosts-file entry.

## 2. Start and create the GM account

```bash
docker compose -f infra/compose.prod.yaml --env-file infra/.env.prod up -d --build --wait
docker compose -f infra/compose.prod.yaml --env-file infra/.env.prod exec -T api \
  python -m loreforge_api.identity.cli bootstrap-owner \
  --email you@example.org --display-name "GM" --workspace-name "My table" --password-stdin
```

`bootstrap-owner` reads the password from standard input. Do not put it in shell history.

## 3. Let each player device trust the CA (option A, once)

```bash
docker compose -f infra/compose.prod.yaml --env-file infra/.env.prod \
  cp proxy:/data/caddy/pki/authorities/local/root.crt ./loreforge-root.crt
```

1. Give `loreforge-root.crt` to each player over a channel you trust.
2. Each player imports it as a trusted authority. **Prefer a dedicated browser profile** used only for Loreforge:
   - Chrome/Edge: create a new profile, then *Settings → Privacy and security → Security → Manage certificates → Authorities → Import*, and tick only "Trust this certificate for identifying websites".
   - Firefox: a separate profile, then *Settings → Privacy & Security → Certificates → View Certificates → Authorities → Import*.
   - Importing into the operating system store also works, but then every program on the device trusts it.

**Why a dedicated profile.** Caddy's root has no name constraints: a device that trusts it would accept a certificate for *any* site signed with it.
- Its private key (`root.key`) lives next to it in the `caddy-data` volume.
- Whoever holds that key could impersonate any website to the players' devices.

So treat the volume, and every backup of it, as a secret:
- Only the GM's server account should be able to read it.
- P0-08 backups encrypt it.
- Never hand out `root.key`, only `root.crt`.

**Removing trust.** When a player leaves the table, or the root is replaced or may have leaked, the player deletes the "Caddy Local Authority" entry under *Authorities*, or deletes the dedicated profile.

Things to keep in mind:
- The root is stored in the `caddy-data` volume. **Keep that volume.** If it is lost, a new root is created and every device must import again. Back it up with the database (P0-08).
- The intermediate and leaf certificates renew automatically.

## 4. Option B (public DNS and ACME), not validated in Phase 0

1. Point a public DNS name at the host and forward ports 80 and 443 to it.
2. Set `LOREFORGE_SITE_ADDRESS` to that name, `LOREFORGE_PUBLIC_ORIGIN=https://<name>`, and the ports to 443 and 80.
3. Remove the `tls internal` line from `infra/proxy/Caddyfile`.

No device then needs a CA import, but the proxy becomes reachable from the internet.

## 5. Verify

`scripts/prod-smoke.sh` runs the same checks against a disposable copy of the stack on `https://loreforge.test:28443`:
- the TLS chain, the HTTP→HTTPS redirect and the security headers;
- that readiness and the docs are not public;
- the cookie flags;
- that forged `X-Forwarded-For` headers are ignored;
- the body limit;
- the exposed ports and the network separation;
- that the worker is running;
- that the logs contain no secrets.

The latest results are in `docs/progress/evidence/P0-07.md`.

## What is never exposed

| Item | How it is kept private |
|---|---|
| PostgreSQL | The `backend` network is internal. The proxy cannot even reach it. |
| The API port | It has no host port. |
| `/api/v1/ready`, `/api/v1/docs`, `/api/v1/openapi.json` | They answer 404 through the proxy, and docs are also disabled in production. |
| Uploaded assets | They are served only through authorized API routes, never as static files. |
| Outbound traffic | Only the proxy's `public` network has a route out. The `edge` (proxy↔API) and `backend` networks are internal. A real AI provider will need an egress path for the worker (open decision #2). |

## How the proxy runs

- Caddy runs as uid 10001 with every capability dropped and a read-only root filesystem.
- It listens on 8443/8080 inside the container. Compose maps `LOREFORGE_HTTPS_PORT`/`LOREFORGE_HTTP_PORT` on the host to them.
- HTTP/3 is off: no UDP port is published.
- Its logs carry no request URI and no headers (a `log default` filter). The API's own access log records the route template only.
- The `caddy-data` and `caddy-config` volumes take uid 10001 ownership from the image when they are first created.
  A volume created by an older, root-run proxy needs a one-time fix:

  ```bash
  docker compose -f infra/compose.prod.yaml --env-file infra/.env.prod run --rm --no-deps --user 0 --cap-add CHOWN --entrypoint chown proxy -R 10001:10001 /data /config
  ```

## Known limits

- **Login throttling by address.** When every client reaches the proxy through the same address (for example through Docker's gateway, or players on one NAT), the per-address login limit (30 failures per 15 minutes) is shared. One player mistyping repeatedly can briefly delay others' logins. The per-account limit is unaffected.
- **Rate limits look like an outage.** If a player's browser exceeds 300 requests per minute, the feed shows "connection lost" until the window passes.
- **Closing during an uncertain save.** If the GM closes the tab while a save shows "Not saved yet", the browser warns first. If they leave anyway, the text is gone. Whether the server applied it shows after a reload.
- **AI jobs.** Permission is checked when a worker claims a job, not again during the provider call (at most a few minutes). A GM demoted during that call still gets the result recorded, visible only to whoever may use AI.
