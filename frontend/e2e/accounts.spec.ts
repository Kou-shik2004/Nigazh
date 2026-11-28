import { setupClerkTestingToken } from '@clerk/testing/playwright'
import { expect, test } from '@playwright/test'

import { deleteUser, testCode } from './clerk'
import { removeAccount } from './fixture'

// Sign-up, the demo logins and the account page against Clerk's development instance (frontend design 2, 3.22, 3.27).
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
      await page.getByLabel('Password', { exact: true }).fill(`Rowlight-${Date.now()}-pass`)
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

  for (const [role, title] of [
    ['BUYER', 'Demo Buyer'],
    ['ORGANIZER', 'Demo Organizer'],
  ]) {
    test(`the ${title} signs in with the email and password the page shows`, async ({ page }) => {
      expect(process.env[`DEMO_${role}_EMAIL`], 'the stack has the demo logins').toBeTruthy()
      await setupClerkTestingToken({ page })
      await page.goto('/sign-in')
      // Wide enough to read: the box beside the form once shrank to a few pixels, and every text was still "there".
      const box = page.getByRole('region', { name: 'Try the demo' })
      await expect.poll(async () => (await box.boundingBox())?.width).toBeGreaterThanOrEqual(300)
      const login = page
        .getByRole('region', { name: 'Try the demo' })
        .locator('div')
        .filter({ has: page.getByRole('heading', { name: title }) })
        .last()
      // `allTextContents` does not wait for the page.
      await expect(login.getByRole('definition')).toHaveCount(2)
      const [email = '', password = ''] = await login.getByRole('definition').allTextContents()

      await page.getByLabel('Email address').fill(email)
      await page.getByRole('button', { name: 'Continue', exact: true }).click()
      await page.getByLabel('Password', { exact: true }).fill(password)
      await page.getByRole('button', { name: 'Continue', exact: true }).click()

      await expect(page).toHaveURL('/shows')
    })
  }
})

test('the account page shows Clerk’s profile with Delete account', async ({ page }) => {
  await page.goto('/shows')
  await page.getByRole('link', { name: 'Account' }).click()
  await expect(page).toHaveURL('/account')
  await expect(page).toHaveTitle('Account · Rowlight')

  await page.goto('/account/security')

  await expect(page.getByRole('button', { name: 'Delete account' })).toBeVisible()
})
