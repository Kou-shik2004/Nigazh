# syntax=docker/dockerfile:1
# The frontend's development image: the Vite dev server of the Compose `web` service (frontend design 10, E15).
# There is no production image: production is the static build in S3 behind CloudFront (E14).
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
# slow on Docker Desktop for Mac. `.npmrc` makes the install refuse an unapproved install script.
RUN --mount=type=cache,target=/home/node/.npm,uid=1000,gid=1000 npm ci

COPY tsconfig.json tsconfig.app.json tsconfig.node.json tsconfig.e2e.json vite.config.ts index.html ./
COPY public ./public
COPY src ./src
CMD ["npm", "run", "dev"]
