import { createRequire } from 'node:module'

import AxeBuilder from '@axe-core/playwright'
import { test as base, type Page } from '@playwright/test'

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

// Playwright 1.65.x ships Firefox build 1572, which crashes the page ("frame.evaluate: Page crashed") once axe has read
// `ariaLabelledByElements` (microsoft/playwright#43967 and #44135, Mozilla bug 2090055); the Show form has
// `aria-labelledby` sections. Fixed in Playwright 1.66. Until then Firefox runs every test but the axe scan, and axe
// still runs in Chromium and WebKit (Koushik, 6 Dec, V1.1 13).
const playwrightVersion = (
  createRequire(import.meta.url)('@playwright/test/package.json') as { version: string }
).version

/**
 * axe's violations on the page at rest; none in Firefox while Playwright is 1.65.x (the crash above). A scan during a
 * transition reads colours no one sees at rest: after "Cancel this show" is clicked the pointer still hovers it, the
 * dialog's backdrop ends that hover only when WebKit next hit-tests, and the scan measured the fade (contrast 2.86 to
 * 3.73; 2 of 10 runs failed, and 9 of 10 when the scan only waited, because the wait itself set the fade off, V1.1 13).
 * So the pointer leaves first, and then the finite animations and transitions are waited for (the live dot's never
 * ends).
 */
export async function axeViolations(
  page: Page,
  builder: AxeBuilder = new AxeBuilder({ page }),
): Promise<Awaited<ReturnType<AxeBuilder['analyze']>>['violations']> {
  await page.mouse.move(0, 0)
  await page.evaluate(() =>
    Promise.all(
      document
        .getAnimations()
        .filter((animation) => animation.effect?.getComputedTiming().endTime !== Infinity)
        // A transition the page cancels (a hover that ends early) rejects `finished`; it has ended all the same.
        .map((animation) => animation.finished.catch(() => undefined)),
    ),
  )
  const info = test.info()
  if (info.project.name === 'firefox') {
    const [major = 0, minor = 0] = playwrightVersion.split('.').map(Number)
    if (major > 1 || minor >= 66) {
      throw new Error(
        `Playwright ${playwrightVersion} has Firefox's fix: remove the axe skip in e2e/test.ts`,
      )
    }
    info.annotations.push({
      type: 'axe skipped',
      description: 'Firefox build 1572 crashes under axe (#43967)',
    })
    return []
  }
  return (await builder.analyze()).violations
}
