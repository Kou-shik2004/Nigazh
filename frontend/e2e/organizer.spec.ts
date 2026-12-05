import { clerk, setupClerkTestingToken } from '@clerk/testing/playwright'
import { expect, type Page } from '@playwright/test'

import { deleteUser, ensureUser } from './clerk'
import { decideProfile, removeAccount } from './fixture'
import { apply } from './organizer'
import { test } from './test'

// A new Organizer from sign-up to decision, and what the API says to the same calls made directly (frontend 2, 3.22,
// 3.23). A fresh user in a signed-out browser, removed afterwards.
test.use({ storageState: { cookies: [], origins: [] } })

// The status the API gives a call made with this page's own session.
function statusOf(page: Page, method: string, path: string) {
  return page.evaluate(
    async ([verb, url]) => {
      const { Clerk } = window as unknown as {
        Clerk: { session: { getToken: () => Promise<string> } }
      }
      const answer = await fetch(url, {
        method: verb,
        headers: { Authorization: `Bearer ${await Clerk.session.getToken()}` },
      })
      return answer.status
    },
    [method, path] as const,
  )
}

test('a new Organizer applies, waits, and can apply again after a refusal', async ({ page }) => {
  const email = `e2e-apply-${Date.now()}+clerk_test@example.com`
  await ensureUser(email, 'E2E')
  await setupClerkTestingToken({ page })
  try {
    await page.goto('/')
    await clerk.signIn({ page, emailAddress: email })

    // Still a Buyer: no Organizer page, and the API says the same.
    await page.goto('/organizer/shows')
    await expect(
      page.getByRole('heading', { level: 1, name: "You don't have access to this page." }),
    ).toBeVisible()
    expect(await statusOf(page, 'GET', '/api/v1/organizer/shows')).toBe(403)

    await page.goto('/organizer/apply')
    await apply(page)
    await expect(page.getByText('We’ll email you as soon as there is an answer.')).toBeVisible()

    // Pending: the Shows table sends them back here.
    await page.goto('/organizer/shows')
    await expect(page).toHaveURL('/organizer/apply')

    decideProfile(email, 'rejected')
    await page.reload()
    await page.getByRole('button', { name: 'Apply again' }).click()
    await expect(page.getByRole('textbox', { name: 'Organization name' })).toHaveValue('E2E Live')
    await page.getByRole('button', { name: 'Send application' }).click()
    await expect(page.getByText('We’ll email you as soon as there is an answer.')).toBeVisible()
  } finally {
    await deleteUser(email)
    removeAccount(email)
  }
})

test('the Organizer sign-up page is open to a signed-out visitor', async ({ page }) => {
  await page.goto('/organizer/sign-up')

  await expect(page.getByRole('textbox', { name: 'Email address' })).toBeVisible()
  await expect(page).toHaveTitle('Organizer sign-up · Nigazh')
})
