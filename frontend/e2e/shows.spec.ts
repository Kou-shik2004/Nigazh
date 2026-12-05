import { expect } from '@playwright/test'

import { insertScriptShow, removeScriptShow, scriptShow, testShow } from './fixture'
import { test } from './test'

// The walking skeleton (frontend design 10, E16): a Buyer signed in by Clerk sees a Show that is stored in Postgres,
// through Nginx, the API and the built frontend. The Buyer's session is the one `setup.ts` saved.
test('the index page leads a signed-in Buyer to the Show list', async ({ page }) => {
  await page.goto('/')

  await expect(page).toHaveURL('/shows')
  await expect(page.getByRole('heading', { level: 1, name: 'Shows' })).toBeVisible()
})

test('a signed-in Buyer sees the Show stored in Postgres, with its date in India time', async ({
  page,
}) => {
  await page.goto('/shows')

  const card = page.getByRole('listitem').filter({ hasText: testShow.name })

  await expect(card.getByRole('heading', { level: 2, name: testShow.name })).toBeVisible()
  await expect(card).toContainText(testShow.performer)
  await expect(card).toContainText(testShow.where)
  // 20:30 UTC on 5 Dec 2099 is 2:00 am on 6 Dec in India.
  await expect(card).toContainText(testShow.when)
  await expect(page).toHaveTitle('Shows · Nigazh')
})

test('the search and the city are kept in the URL, and a reload shows the same list', async ({
  page,
}) => {
  await page.goto('/shows')
  const city = page.getByRole('group', { name: 'City' }).getByRole('button', { name: 'Testville' })
  await city.click()
  await page.getByRole('searchbox', { name: 'Search shows or performers' }).fill('Midnight')
  await expect(page).toHaveURL('/shows?city=Testville&text=Midnight')

  await page.reload()

  await expect(page.getByRole('searchbox')).toHaveValue('Midnight')
  await expect(city).toHaveAttribute('aria-pressed', 'true')
  await expect(
    page.getByRole('listitem').getByRole('heading', { level: 2, name: testShow.name }),
  ).toBeVisible()
  await expect(page.getByRole('listitem')).toHaveCount(1)
})

// Coverage 06, item 12 (XF7): what an Organizer typed is text on the page, never markup that runs.
test('script-like text in a Show is shown as text on the list and the page', async ({ page }) => {
  const dialogs: string[] = []
  page.on('dialog', (dialog) => {
    dialogs.push(dialog.message())
    void dialog.dismiss()
  })
  insertScriptShow()
  try {
    // With a search text: the server keeps a list without one for a minute (3.16), made before this Show was.
    await page.goto('/shows?city=Testville&text=pwned')
    await page.getByRole('link', { name: scriptShow.name }).click()

    await expect(page.getByRole('heading', { level: 1, name: scriptShow.name })).toBeVisible()
    await expect(page.getByText(scriptShow.performer)).toBeVisible()
    await expect(page.getByText(scriptShow.description)).toBeVisible()
    await expect(page.locator('img[src="x"]')).toHaveCount(0)
    expect(await page.evaluate(() => 'pwned' in window)).toBe(false)
    expect(dialogs).toEqual([])
  } finally {
    removeScriptShow()
  }
})

// A Poster comes from the Poster store, another address than the page's: the policy must let it through (14-05). No file
// is there, so no picture arrives; what must not happen is the browser refusing to ask.
test('the page policy lets a Poster be asked for from the local store', async ({ page }) => {
  await page.goto('/shows')
  await expect(page.getByRole('heading', { level: 1, name: 'Shows' })).toBeVisible()

  const refused = await page.evaluate(
    () =>
      new Promise<boolean>((done) => {
        document.addEventListener('securitypolicyviolation', () => done(true))
        const picture = new Image()
        // A refusal by the policy is reported before the picture's own error.
        picture.onerror = () => setTimeout(() => done(false), 100)
        picture.src = 'http://127.0.0.1:8333/concert-posters/posters/none.webp'
      }),
  )

  expect(refused).toBe(false)
})
