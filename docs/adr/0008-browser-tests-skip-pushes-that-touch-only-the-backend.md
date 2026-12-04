# The browser tests skip a push that touches only the backend

Replaced by ADR 0016 (4 Dec 2026): the browser tests left CI and run with `task check`.

A push that changed only `backend/` started the whole frontend workflow, about ten minutes with the Playwright run, because
the workflow listed `backend/**` as a trigger (the generated API client has to follow the backend's API). The checks job
needs that trigger: it holds the API contract gate. The browser tests do not: a backend-only commit changes what the browser
sees only through the generated client, which lives in `frontend/` and is part of the same commit.

## Decision

A small `changes` job compares the push with the commit before it. The browser tests run when any changed file is outside
`backend/` (the frontend, the Nginx edge, the compose files, `.env.example`, `lefthook.yml`, the workflow itself), and always
for a pull request, a manual run, the schedule, or a push with nothing to compare. The schedule is now daily, not weekly, so a
backend change that broke the browser tests is found within a day. A backend-only push finishes in the checks job's time,
about four minutes, instead of ten.

## Options not taken

- **Run the browser tests beside the checks** to save the wait: they serve the staging build that the checks job made and
  keeps for the deploy, so they would have to build it again, and the build that is tested would no longer be the build that
  is published.
- **Cache the Playwright browsers** (about a minute): the workflows restore no cache, so no run can plant code in another
  (standard 12, supply chain).
- **A faster runner:** a private repository gets standard two-core runners on every plan; larger runners need GitHub Team or
  Enterprise and a payment method. Self-hosted runners are free but tie CI to one machine.

## Cost

A backend change that breaks the browser tests is found by the next frontend push or the daily run, not by its own push.
The list of paths in the `changes` job repeats the trigger list without `backend/**`; a new trigger path must be added to
both.
