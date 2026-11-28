import { clerk, clerkSetup } from '@clerk/testing/playwright'
import { expect, test as setup } from '@playwright/test'

import { ensureUser } from './clerk'
import { insertTestShow } from './fixture'

// The Buyer is signed in by a server-side sign-in token, never a password: Device Trust interrupts a fresh test browser
// (Clerk's testing docs).
const buyerEmail = 'e2e-buyer+clerk_test@example.com'

// The demo logins the sign-in page shows (3.27), when this stack has them.
async function ensureDemoUsers() {
  for (const role of ['BUYER', 'ORGANIZER']) {
    const email = process.env[`DEMO_${role}_EMAIL`]
    const password = process.env[`DEMO_${role}_PASSWORD`]
    if (email && password) await ensureUser(email, 'Demo', password)
  }
}

// The steps run in order in one worker: the Clerk helpers set up in the first are used in the third.
setup.describe.configure({ mode: 'serial' })

setup('configure Clerk for the tests', async () => {
  await clerkSetup()
})

setup('make the Show and the users', async () => {
  insertTestShow()
  await ensureUser(buyerEmail, 'E2E')
  await ensureDemoUsers()
})

setup('sign the Buyer in and keep the session', async ({ page }) => {
  // Signed out, `/` goes to the sign-in page, which loads Clerk: the helper needs a page where Clerk is loaded.
  await page.goto('/')
  await clerk.signIn({ page, emailAddress: buyerEmail })
  await page.goto('/shows')
  await expect(page.getByRole('heading', { level: 1, name: 'Shows' })).toBeVisible()
  await page.context().storageState({ path: 'playwright/.clerk/buyer.json' })
})
