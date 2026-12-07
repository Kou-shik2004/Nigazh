# The browser tests skip a push that touches only the backend

Status: superseded by [ADR 0016](0016-ci-keeps-the-light-gates-and-the-heavy-ones-run-on-the-development-machine.md)
on 4 Dec 2026, when the browser tests left CI. Accepted on 23 Nov 2026.

## Context

A push that changed only `backend/` started the whole frontend workflow, about ten minutes with the Playwright run,
because the workflow listed `backend/**` as a trigger: the generated API client has to follow the backend's API. The
checks job needs that trigger, since it holds the API contract gate. The browser tests did not: a backend-only commit
changes what the browser sees only through the generated client, which lives in `frontend/` and is part of the same
commit.

## Decision

A small `changes` job compared the push with the commit before it. The browser tests ran when any changed file was
outside `backend/`, and always for a pull request, a manual run, the schedule, or a push with nothing to compare. The
schedule became daily, so a backend change that broke the browser tests was found within a day. A backend-only push
finished in the checks job's time, about four minutes instead of ten.

## Options considered

- Run the browser tests beside the checks: they served the staging build that the checks job made and kept for the
  deploy, so they would have had to build it again, and the tested build would no longer be the published one.
- Cache the Playwright browsers (about a minute): the workflows restore no cache, so no run can plant code in another.
- A faster runner: larger GitHub runners need a paid plan; a self-hosted runner ties CI to one machine.

## Consequences

A backend change that broke the browser tests was found by the next frontend push or the daily run, not by its own
push. The path list in the `changes` job repeated the trigger list, so a new trigger path had to be added to both.
