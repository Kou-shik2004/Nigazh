import AxeBuilder from '@axe-core/playwright'
import { expect, type Page } from '@playwright/test'

import { removeShowsNamed } from './fixture'
import { test } from './test'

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
  await page.getByLabel('Section name').fill('Gold')
  await page.getByLabel('Price per seat (₹)').fill('2500')
  await page.getByRole('button', { name: 'Add a section' }).click()
  await page.getByLabel('Section name').nth(1).fill('Silver')
  await page.getByLabel('Price per seat (₹)').nth(1).fill('999.50')
}

test('an Organizer creates a Show, and the table, the list and the Show page hold it', async ({
  page,
}) => {
  await page.goto('/organizer/shows/new')
  await fill(page)
  await expect(page.getByRole('status')).toHaveText('Seats in total: 400 of at most 15,000')
  await checkPage(page)
  await page.screenshot({ path: 'test-results/show-form-1280.png', fullPage: true })
  await page.getByRole('button', { name: 'Create the show' }).click()

  const heading = page.getByRole('heading', { level: 1, name })
  await expect(heading).toBeVisible()
  await expect(page.getByText(/7 Dec 2099\D+2:00 [ap]m/i)).toHaveCount(2)
  await expect(page.getByRole('row', { name: /Silver/ })).toContainText('₹999.50')
  const id = new URL(page.url()).pathname.split('/').at(-1)

  await page.goto('/organizer/shows')
  await expect(page.getByRole('link', { name })).toBeVisible()
  await page.goto(`/shows?text=${encodeURIComponent('E2E Form')}`)
  await expect(page.getByRole('listitem').getByRole('heading', { level: 2, name })).toBeVisible()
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
  await page.getByRole('button', { name: 'Create the show' }).click()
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
  const dialog = other.getByRole('alertdialog', { name: 'This show changed' })
  await expect(dialog).toBeVisible()
  await expect(other.getByLabel('Performer')).toHaveValue('Second Tab')
  expect((await new AxeBuilder({ page: other }).analyze()).violations).toEqual([])
  await dialog.getByRole('button', { name: 'Reload' }).click()
  await expect(other.getByLabel('Performer')).toHaveValue('First Tab')

  await page.goto('/organizer/shows')
  await expect(page.getByRole('link', { name })).toBeVisible()
  await page.goto(`/shows?text=${encodeURIComponent('E2E Form')}`)
  await expect(page.getByRole('listitem').getByText('First Tab')).toBeVisible()
})

// D34's Organizer flow (14-09): an empty form, then Blocks and a Poster, and a Buyer sees the Show with its Poster.
// The server keeps its copies of the list and the Show page for 60 s, so the Buyer may reload for a minute.
test('an Organizer creates a Show with a Poster, and a Buyer sees it', async ({
  page,
  browser,
}) => {
  test.setTimeout(150_000)
  await page.goto('/organizer/shows/new')
  await fill(page)
  await page.getByRole('button', { name: 'Create the show' }).click()
  await expect(page.getByRole('heading', { level: 1, name })).toBeVisible()
  const id = new URL(page.url()).pathname.split('/').at(-1)

  // A real picture, drawn here: the server opens the file and re-saves it.
  const png = await page.evaluate(() => {
    const canvas = document.createElement('canvas')
    canvas.width = 600
    canvas.height = 800
    const context = canvas.getContext('2d')
    if (context) {
      context.fillStyle = '#3366ff'
      context.fillRect(0, 0, 600, 800)
    }
    return canvas.toDataURL('image/png').split(',')[1] ?? ''
  })
  await page.getByLabel('New poster (JPEG, PNG or WebP, at most 5 MB)').setInputFiles({
    name: 'poster.png',
    mimeType: 'image/png',
    buffer: Buffer.from(png, 'base64'),
  })
  await page.getByRole('button', { name: 'Upload this poster' }).click()
  await expect(page.getByRole('status').filter({ hasText: 'saved' })).toBeVisible()
  const alt = `Poster for ${name}`
  const loaded = (target: Page) =>
    target.getByRole('img', { name: alt }).evaluate((img: HTMLImageElement) => img.naturalWidth)
  await expect.poll(() => loaded(page)).toBeGreaterThan(0)
  await checkPage(page)

  const buyer = await browser.newContext({ storageState: 'playwright/.clerk/buyer.json' })
  const visit = await buyer.newPage()
  await expect(async () => {
    await visit.goto(`/shows/${id}`)
    await expect(visit.getByRole('img', { name: alt })).toBeVisible({ timeout: 3000 })
  }).toPass({ timeout: 80_000 })
  await expect.poll(() => loaded(visit)).toBeGreaterThan(0)
  await visit.goto(`/shows?text=${encodeURIComponent('E2E Form')}`)
  const card = visit.getByRole('listitem').filter({ hasText: name })
  await expect(card.locator('img')).toBeVisible()
  await buyer.close()
})
