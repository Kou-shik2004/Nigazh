import { clerk, clerkSetup } from '@clerk/testing/playwright'
import { expect, test as setup } from '@playwright/test'

import { insertTestShow } from './fixture'

// Clerk's development instance, not a mock (frontend design 10, E16): the Buyer is a real user there, signed in by a
// server-side sign-in token. `+clerk_test` addresses make Clerk send no email. Never a password: Device Trust interrupts
// a fresh test browser (Clerk's testing docs).
const buyerEmail = 'e2e-buyer+clerk_test@example.com'
const clerkApi = 'https://api.clerk.com/v1'

// `clerk.signIn` needs the user to exist. Made once; every later run finds it.
async function ensureBuyer() {
  const headers = {
    Authorization: `Bearer ${process.env.CLERK_SECRET_KEY}`,
    'Content-Type': 'application/json',
  }
  const found = await fetch(`${clerkApi}/users?email_address=${encodeURIComponent(buyerEmail)}`, {
    headers,
  })
  expect(found.status, 'Clerk lists users by email').toBe(200)
  if (((await found.json()) as unknown[]).length > 0) return
  const made = await fetch(`${clerkApi}/users`, {
    method: 'POST',
    headers,
    body: JSON.stringify({
      email_address: [buyerEmail],
      first_name: 'E2E',
      last_name: 'Buyer',
      skip_password_requirement: true,
    }),
  })
  expect(made.status, 'Clerk makes the test Buyer').toBe(200)
}

// The steps run in order in one worker: the Clerk helpers set up in the first are used in the third.
setup.describe.configure({ mode: 'serial' })

setup('configure Clerk for the tests', async () => {
  await clerkSetup()
})

setup('make the Show and the Buyer', async () => {
  insertTestShow()
  await ensureBuyer()
})

setup('sign the Buyer in and keep the session', async ({ page }) => {
  // Signed out, `/` goes to the sign-in page, which loads Clerk: the helper needs a page where Clerk is loaded.
  await page.goto('/')
  await clerk.signIn({ page, emailAddress: buyerEmail })
  await page.goto('/shows')
  await expect(page.getByRole('heading', { level: 1, name: 'Shows' })).toBeVisible()
  await page.context().storageState({ path: 'playwright/.clerk/buyer.json' })
})
