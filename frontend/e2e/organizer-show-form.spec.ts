import AxeBuilder from '@axe-core/playwright'
import { expect, type Page, test } from '@playwright/test'

import { removeShowsNamed } from './fixture'

// The Show form against the real stack (14-07): an approved Organizer creates a Show with two Blocks, and every page
// shows it. Its name tries to be markup and stays text (coverage 06, item 12).
test.use({ storageState: 'playwright/.clerk/organizer.json' })

const name = '<script>window.pwned=1</script> E2E Form'

test.beforeEach(() => removeShowsNamed(name))
test.afterEach(() => removeShowsNamed(name))

async function checkPage(page: Page) {
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([])
  const before = page.viewportSize()
  await page.setViewportSize({ width: 360, height: 800 })
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    ),
  ).toBeLessThanOrEqual(0)
  await page.waitForTimeout(800)
  await page.screenshot({ path: `test-results/show-form-360.png`, fullPage: true })
  if (before) await page.setViewportSize(before)
}

async function fill(page: Page) {
  await page.getByLabel('Venue').selectOption({ label: 'E2E Arena, Testville' })
  await page.getByLabel('Show name').fill(name)
  await page.getByLabel('Performer').fill('E2E Performer')
  await page.getByLabel('Show starts').fill('2099-12-07T02:00')
  await page.getByLabel('Booking opens', { exact: true }).fill('2099-11-01T10:00')
  await page.getByLabel('Refund deadline').fill('2099-12-01T10:00')
  await page.getByLabel('Block name').fill('Gold')
  await page.getByLabel('Price per Seat (₹)').fill('2500')
  await page.getByRole('button', { name: 'Add a Block' }).click()
  await page.getByLabel('Block name').nth(1).fill('Silver')
  await page.getByLabel('Price per Seat (₹)').nth(1).fill('999.50')
}

test('an Organizer creates a Show, and the table, the list and the Show page hold it', async ({
  page,
}) => {
  await page.goto('/organizer/shows/new')
  await fill(page)
  await expect(page.getByRole('status')).toHaveText('Seats in total: 400 of at most 15,000')
  await checkPage(page)
  await page.screenshot({ path: 'test-results/show-form-1280.png', fullPage: true })
  await page.getByRole('button', { name: 'Create the Show' }).click()

  const heading = page.getByRole('heading', { level: 1, name })
  await expect(heading).toBeVisible()
  await expect(page.getByText(/7 Dec 2099\D+2:00 [ap]m/i)).toHaveCount(2)
  await expect(page.getByRole('row', { name: /Silver/ })).toContainText('₹999.50')
  const id = new URL(page.url()).pathname.split('/').at(-1)

  await page.goto('/organizer/shows')
  await expect(page.getByRole('link', { name })).toBeVisible()
  await page.goto(`/shows?text=${encodeURIComponent('E2E Form')}`)
  await expect(page.getByRole('heading', { level: 2, name })).toBeVisible()
  await page.goto(`/shows/${id}`)
  await expect(heading).toBeVisible()
  expect(await page.evaluate(() => 'pwned' in window)).toBe(false)
})

// Two tabs edit the same Show (14-08): the second save is refused and reloads; the table and the public list follow.
test('a stale edit asks to reload, and the saved change is seen everywhere', async ({
  page,
  context,
}) => {
  await page.goto('/organizer/shows/new')
  await fill(page)
  await page.getByRole('button', { name: 'Create the Show' }).click()
  await expect(page.getByRole('heading', { level: 1, name })).toBeVisible()
  const edit = `${new URL(page.url()).pathname}/edit`

  await page.goto(edit)
  const other = await context.newPage()
  await other.goto(edit)
  await expect(other.getByLabel('Performer')).toHaveValue('E2E Performer')

  await page.getByLabel('Performer').fill('First Tab')
  await page.getByRole('button', { name: 'Save the changes' }).click()
  await expect(page.getByRole('heading', { level: 1, name })).toBeVisible()
  await expect(page.getByText('First Tab', { exact: true })).toBeVisible()

  await other.getByLabel('Performer').fill('Second Tab')
  await other.getByRole('button', { name: 'Save the changes' }).click()
  const dialog = other.getByRole('alertdialog', { name: 'This Show changed' })
  await expect(dialog).toBeVisible()
  await expect(other.getByLabel('Performer')).toHaveValue('Second Tab')
  expect((await new AxeBuilder({ page: other }).analyze()).violations).toEqual([])
  await dialog.getByRole('button', { name: 'Reload' }).click()
  await expect(other.getByLabel('Performer')).toHaveValue('First Tab')

  await page.goto('/organizer/shows')
  await expect(page.getByRole('link', { name })).toBeVisible()
  await page.goto(`/shows?text=${encodeURIComponent('E2E Form')}`)
  await expect(page.getByText('First Tab')).toBeVisible()
})
