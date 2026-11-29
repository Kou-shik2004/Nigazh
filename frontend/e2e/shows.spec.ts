import { expect, test } from '@playwright/test'

import { testShow } from './fixture'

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
  await expect(page).toHaveTitle('Shows · Rowlight')
})

test('the search and the city are kept in the URL, and a reload shows the same list', async ({
  page,
}) => {
  await page.goto('/shows')
  await page.getByRole('combobox', { name: 'City' }).selectOption('Testville')
  await page.getByRole('searchbox', { name: 'Search Shows or performers' }).fill('Midnight')
  await expect(page).toHaveURL('/shows?city=Testville&text=Midnight')

  await page.reload()

  await expect(page.getByRole('searchbox')).toHaveValue('Midnight')
  await expect(page.getByRole('combobox', { name: 'City' })).toHaveValue('Testville')
  await expect(page.getByRole('heading', { level: 2, name: testShow.name })).toBeVisible()
  await expect(page.getByRole('listitem')).toHaveCount(1)
})
