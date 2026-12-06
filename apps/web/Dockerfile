# Development image: Vite dev server with /api proxy. A production static build
# behind the HTTPS reverse proxy is planned in ADR-0002 (validated in P0-07).
FROM node:22-slim
WORKDIR /app
RUN chown node:node /app
USER node
COPY --chown=node:node package.json package-lock.json ./
RUN npm ci --no-fund --no-audit
COPY --chown=node:node . .
ENV LOREFORGE_WEB_HOST=0.0.0.0
EXPOSE 5173
CMD ["npx", "vite"]
