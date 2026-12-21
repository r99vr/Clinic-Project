# Builds the dashboard and serves it with Caddy (Caddyfile is mounted by docker-compose).
FROM node:22-alpine AS build
WORKDIR /web
COPY package.json package-lock.json ./
RUN npm ci
COPY . ./
RUN npm run build

FROM caddy:2
COPY --from=build /web/dist /srv/web
