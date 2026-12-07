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
COPY --from=build /app/dist /srv
# The Caddyfile is mounted read-only by compose; the CA and certificates live in /data.

FROM deps AS dev
ENV LOREFORGE_WEB_HOST=0.0.0.0
EXPOSE 5173
CMD ["npx", "vite"]
