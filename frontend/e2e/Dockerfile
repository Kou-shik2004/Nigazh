# The browser tests' image (scripts/check.sh): Playwright's own, with the Docker CLI and its Compose plugin added,
# because the fixture prepares the data with `docker compose exec` (e2e/fixture.ts) and Playwright's image has no
# Docker. Both binaries are static; both images are pinned by version and digest, as every image here.
FROM docker:29.10.1-cli@sha256:4e60c31615e83523afbb59773b25d055c0da9edcd5f80a4c6a6eebad49de1a25 AS docker

FROM mcr.microsoft.com/playwright:v1.65.1-noble@sha256:1507cbfc550a63a6b7396791ca4f00df17beb56342d2447b3f106c306f525579
COPY --from=docker /usr/local/bin/docker /usr/local/bin/docker
COPY --from=docker /usr/local/libexec/docker/cli-plugins/docker-compose /usr/local/libexec/docker/cli-plugins/docker-compose
