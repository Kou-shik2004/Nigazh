import { test as base } from '@playwright/test'

import { resetRateLimits } from './fixture'

// Every spec's `test`. Chromium, Firefox and WebKit run one after another from one address, so without this the later
// browsers start with the earlier ones' rate limit counts and are answered "Too many tries" (6 Dec, the first run of all
// three in `task check`). A project never shares a worker with another, and a worker fixture runs once per worker, so the
// counts are removed at the start of each browser's run (testing.md: reset the limiter between budgets).
export const test = base.extend<object, { freshRateLimits: void }>({
  freshRateLimits: [
    // eslint-disable-next-line no-empty-pattern -- Playwright reads the fixture's dependencies from this pattern.
    async ({}, use) => {
      resetRateLimits()
      await use()
    },
    { scope: 'worker', auto: true },
  ],
})
