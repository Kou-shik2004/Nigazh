import { setupClerkTestingToken } from '@clerk/testing/playwright'
import { expect } from '@playwright/test'

import { deleteUser, testCode } from './clerk'
import { removeAccount } from './fixture'
import { test } from './test'

// Sign-up and the account page against Clerk's development instance (frontend design 2, 3.22, 3.27).
const signedOut = { cookies: [], origins: [] }

test.describe('signed out', () => {
  test.use({ storageState: signedOut })

  test('a new Buyer signs up, confirms the emailed code and lands on the Show list', async ({
    page,
  }) => {
    const email = `e2e-signup-${Date.now()}+clerk_test@example.com`
    await setupClerkTestingToken({ page })
    try {
      await page.goto('/sign-in')
      await page.getByRole('link', { name: 'Sign up' }).click()
      await expect(page).toHaveURL(/\/sign-up/)
      await page.getByLabel('Email address').fill(email)
      await page.getByLabel('Password', { exact: true }).fill(`Nigazh-${Date.now()}-pass`)
      // The code box shows before Clerk has sent the code, and a code typed before that is refused.
      const sent = page.waitForResponse(/prepare_verification/)
      await page.getByRole('button', { name: 'Continue', exact: true }).click()
      await sent
      await page.getByRole('textbox', { name: 'Enter verification code' }).fill(testCode)

      await expect(page).toHaveURL('/shows')
      await expect(page.getByRole('heading', { level: 1, name: 'Shows' })).toBeVisible()
      await expect(page.getByRole('button', { name: 'Sign out' })).toBeVisible()
    } finally {
      await deleteUser(email)
      removeAccount(email)
    }
  })
})

// V1.1 03: Clerk's own Delete button is switched off at Clerk; deleting is our own section under Clerk's profile.
test('the account page shows Clerk’s profile and our Delete account section', async ({ page }) => {
  await page.goto('/shows')
  await page.getByRole('link', { name: 'Account' }).click()
  await expect(page).toHaveURL('/account')
  await expect(page).toHaveTitle('Account · Nigazh')

  await expect(page.getByRole('heading', { level: 2, name: 'Delete account' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Delete account' })).toHaveCount(1)
})
