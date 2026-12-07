# Stages:
#   dev   - Vite dev server with the /api proxy (infra/compose.yaml, 127.0.0.1 only)
#   build - the static production bundle (no server configuration or secret inside)
#   proxy - Caddy serving that bundle and reverse-proxying /api (infra/compose.prod.yaml)
FROM node:22-slim AS deps
WORKDIR /app
RUN chown node:node /app
USER node
COPY --chown=node:node package.json package-lock.json ./
RUN npm ci --no-fund --no-audit
COPY --chown=node:node . .

FROM deps AS build
RUN npm run build

FROM caddy:2.10 AS proxy
# Runs as an unprivileged user on ports 8080/8443. The image grants the binary
# cap_net_bind_service as a file capability, which a non-root process with every
# capability dropped cannot exec, and which is not needed above port 1024: remove it.
RUN setcap -r /usr/bin/caddy \
  && addgroup -S -g 10001 caddy && adduser -S -D -H -u 10001 -G caddy caddy \
  && mkdir -p /data /config && chown -R 10001:10001 /data /config
COPY --from=build /app/dist /srv
USER 10001:10001
# The Caddyfile is mounted read-only by compose; the CA and certificates live in /data,
# a named volume that takes this ownership when first created.

FROM deps AS dev
ENV LOREFORGE_WEB_HOST=0.0.0.0
EXPOSE 5173
CMD ["npx", "vite"]
