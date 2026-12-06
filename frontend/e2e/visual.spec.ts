// Playwright's own `test`, not `./test`: these pages get fixed API answers, so they use no rate limit, and the image
// they run in (`scripts/visual.sh`) has no Docker for `./test`'s reset of the limits (V1.1 13).
import { expect, test } from '@playwright/test'

import { showAnswer, showsAnswer, venuesAnswer } from '../src/test/answers'

// The Show list (14-04) as the built site draws it, signed in. The API's answers are fixed here, so the picture does not
// change with what the database holds.
test.describe('the Show list', () => {
  test.use({ baseURL: 'http://localhost:8080', storageState: 'playwright/.clerk/buyer.json' })

  for (const width of [360, 768, 1280, 1920]) {
    test(`the Show list at ${width} px`, async ({ page }) => {
      await page.route('**/api/v1/shows*', (route) => route.fulfill({ json: showsAnswer }))
      await page.route('**/api/v1/venues*', (route) => route.fulfill({ json: venuesAnswer }))
      await page.setViewportSize({ width, height: 900 })
      await page.goto('/shows')
      // The first show is named twice, in the "Next show" feature and in the list.
      const featured = page.getByRole('region', { name: 'Next show' })
      await expect(
        featured.getByRole('heading', { level: 2, name: 'Midnight Ragas' }),
      ).toBeVisible()
      await page.evaluate(() => document.fonts.ready)

      await expect(page).toHaveScreenshot(`shows-${width}.png`, {
        fullPage: true,
        animations: 'disabled',
      })
    })
  }
})

// The Show page (14-05), before booking opens, with its countdown masked.
test.describe('the Show page', () => {
  test.use({ baseURL: 'http://localhost:8080', storageState: 'playwright/.clerk/buyer.json' })

  for (const width of [360, 768, 1280, 1920]) {
    test(`the Show page at ${width} px`, async ({ page }) => {
      const later = { ...showAnswer, bookingOpensAt: '2099-11-25T04:30:00Z' }
      const dated = { ...later, bookingClosesAt: '2099-12-05T20:30:00Z' }
      await page.route(`**/api/v1/shows/${showAnswer.id}`, (route) =>
        route.fulfill({ json: { ...dated, startsAt: '2099-12-05T20:30:00Z' } }),
      )
      await page.setViewportSize({ width, height: 900 })
      await page.goto(`/shows/${showAnswer.id}`)
      await expect(page.getByRole('heading', { level: 1, name: 'Midnight Ragas' })).toBeVisible()
      await page.evaluate(() => document.fonts.ready)
      // The booking panel's long label once made the page wider than a phone.
      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      )
      expect(overflow).toBe(0)

      await expect(page).toHaveScreenshot(`show-${width}.png`, {
        fullPage: true,
        animations: 'disabled',
        mask: [page.getByRole('timer')],
      })
    })
  }
})

// The component page at the four widths, compared with committed images (frontend design 10, E16; standard 11, F69, F91).
// A change fails until the images are approved with `scripts/visual.sh --update-snapshots` (or the CI run started by hand).
// The script uses the Playwright image: fonts and anti-aliasing differ per system, so an image made outside it never
// matches. Animations are switched off by Playwright; what moves on its own (the spinners) is masked.
for (const width of [360, 768, 1280, 1920]) {
  test(`the component page at ${width} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    await page.goto('/dev/components')
    // The dev server answers `index.html` even when it cannot compile the app and draws an error overlay instead (the first
    // baselines of 04-11 were pictures of one), so the page must be the component page before it is photographed.
    await expect(page.getByRole('heading', { level: 1, name: 'Components' })).toBeVisible()
    await page.evaluate(() => document.fonts.ready)

    await expect(page).toHaveScreenshot(`components-${width}.png`, {
      fullPage: true,
      animations: 'disabled',
      mask: [page.locator('.animate-spin')],
    })
  })
}
