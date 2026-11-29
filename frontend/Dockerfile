# syntax=docker/dockerfile:1
# The frontend's development image: the Vite dev server of the Compose `web` service (frontend design 10, E15).
# There is no production image: production is the static build in S3 behind CloudFront (E14). The `staging` target
# is Nginx with the staging build inside (docker-compose.staging.yml).
# Node is pinned to an exact release that is more than 7 days old (frontend/.node-version, the CI's Node).
FROM node:26.13.1-trixie-slim AS dev
WORKDIR /app/frontend
RUN chown node:node /app/frontend

# The image's Node bundles npm 11, which ignores `allowScripts`; install the npm the project pins (stack file,
# Package manager). The version is read from package.json so it is written in one place.
COPY package.json package-lock.json .npmrc ./
RUN npm install --global "npm@$(node -p "require('./package.json').packageManager.split('@')[1]")"

# By number, so a host can check it is not root without reading /etc/passwd (hadolint DL3066).
USER 1000:1000
# Dependencies live in the image, not on the bind mount: a mounted node_modules is what makes file watching
# slow where Docker runs in a VM. `.npmrc` makes the install refuse an unapproved install script.
RUN --mount=type=cache,target=/home/node/.npm,uid=1000,gid=1000 npm ci

COPY tsconfig.json tsconfig.app.json tsconfig.node.json tsconfig.e2e.json vite.config.ts index.html ./
COPY public ./public
COPY src ./src
CMD ["npm", "run", "dev"]

# The staging build (the settings of scripts/build-staging.sh). Root only here: Vite writes `dist/` and the route tree
# beside files the earlier stage copied as root, and this stage is thrown away.
FROM dev AS staging-build
# hadolint ignore=DL3002
USER 0:0
ARG VITE_CLERK_PUBLISHABLE_KEY
ARG VITE_DEMO_BUYER_EMAIL
# The demo passwords are public by design: the sign-in page prints them (3.27).
# hadolint ignore=DL3064
ARG VITE_DEMO_BUYER_PASSWORD
ARG VITE_DEMO_ORGANIZER_EMAIL
# hadolint ignore=DL3064
ARG VITE_DEMO_ORGANIZER_PASSWORD
# The site address is a placeholder: a staging build needs an https one and only link previews read it. Faro sends to
# the collector through the SSH tunnel; the Turnstile key is Cloudflare's always-pass test key.
ENV VITE_ENVIRONMENT=staging \
    VITE_SITE_URL=https://staging.rowlight.invalid \
    VITE_FARO_URL=http://localhost:12347/collect \
    VITE_TURNSTILE_SITE_KEY=1x00000000000000000000AA
RUN npx vite build && rm -r dist/staging/.vite

FROM nginx:1.30.6-alpine AS staging
COPY --from=staging-build /app/frontend/dist/staging /usr/share/nginx/html

