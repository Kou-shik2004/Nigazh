import AxeBuilder from '@axe-core/playwright'
import { expect, type Page } from '@playwright/test'

import { insertOwnShow, otherShowId, ownShow, removeOwnShow, testShow } from './fixture'
import { organizerEmail } from './organizer'
import { test } from './test'

// The approved Organizer's pages against the real stack (14-06): their own Shows only, and a cancel that every page
// shows. The session is the one `setup.ts` saved.
test.use({ storageState: 'playwright/.clerk/organizer.json' })

test.beforeEach(() => insertOwnShow(organizerEmail))
test.afterEach(() => removeOwnShow())

// No accessibility violation, and nothing to scroll sideways on a phone.
async function checkPage(page: Page) {
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([])
  const before = page.viewportSize()
  await page.setViewportSize({ width: 360, height: 800 })
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    ),
  ).toBeLessThanOrEqual(0)
  if (before) await page.setViewportSize(before)
}

test('an Organizer cancels their own Show, and every page shows it', async ({ page }) => {
  // The last step may wait out the public Show page's copy.
  test.setTimeout(120_000)
  const search = `/shows?text=${encodeURIComponent(ownShow.name)}`
  // The list's card, and every heading with the name (the featured Show names it too).
  const anyHeading = page.getByRole('heading', { level: 2, name: ownShow.name })
  const publicCard = page
    .getByRole('listitem')
    .getByRole('heading', { level: 2, name: ownShow.name })
  await page.goto(search)
  await expect(publicCard).toBeVisible()

  await page.goto('/organizer/shows')
  const row = page.getByRole('row').filter({ hasText: ownShow.name })
  await expect(row).toContainText('On sale')
  // Another Organizer's Show is not in the table.
  await expect(page.getByRole('link', { name: testShow.name })).toHaveCount(0)
  await checkPage(page)

  await row.getByRole('link', { name: ownShow.name }).click()
  await expect(page.getByRole('heading', { level: 1, name: ownShow.name })).toBeVisible()
  await expect(page.getByText('E2E Arena, Testville')).toBeVisible()
  await checkPage(page)

  await page.getByRole('button', { name: 'Cancel this show' }).click()
  const dialog = page.getByRole('alertdialog', { name: 'Cancel this show?' })
  await expect(dialog).toBeVisible()
  await checkPage(page)
  await dialog.getByRole('button', { name: 'Yes, cancel the show' }).click()

  await expect(page.getByText('This show is cancelled.')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Cancel this show' })).toHaveCount(0)
  await page.goBack()
  await expect(row).toContainText('Cancelled')
  // The public list holds published Shows only.
  await page.goto(search)
  await expect(page.getByRole('heading', { level: 1, name: 'Shows' })).toBeVisible()
  await expect(page.locator('[aria-busy="false"]').first()).toBeAttached()
  await expect(anyHeading).toHaveCount(0)
  // The public Show page is a copy kept 60 s that a cancel does not delete (3.16), and the Organizer's own page has just
  // read it for the Poster: it says the Show is cancelled within that minute.
  await expect(async () => {
    await page.goto(`/shows/${ownShow.id}`)
    await expect(page.getByText('This show is cancelled.', { exact: false })).toBeVisible()
  }).toPass({ intervals: [5_000], timeout: 70_000 })
})

test("another Organizer's Show is said to be gone", async ({ page }) => {
  await page.goto(`/organizer/shows/${otherShowId}`)

  await expect(
    page.getByRole('heading', { level: 1, name: 'This show no longer exists' }),
  ).toBeVisible()
})
