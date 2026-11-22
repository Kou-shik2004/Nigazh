import { expect, test } from '@playwright/test'

// The component page at the four widths, compared with committed images (frontend design 10, E16; standard 11, F69, F91).
// A change fails until the images are approved with `--update-snapshots`. The images are made on Linux, by the CI run that
// started by hand (`.github/workflows/frontend.yml`): fonts and anti-aliasing differ per system, so a Mac image never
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
