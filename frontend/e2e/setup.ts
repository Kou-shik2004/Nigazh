import { clerk, clerkSetup } from '@clerk/testing/playwright'
import { expect, test as setup } from '@playwright/test'

import { ensureUser } from './clerk'
import { decideProfile, insertTestShow, resetRateLimits } from './fixture'
import { apply, organizerEmail } from './organizer'

// The Buyer is signed in by a server-side sign-in token, never a password: Device Trust interrupts a fresh test browser
// (Clerk's testing docs).
const buyerEmail = 'e2e-buyer+clerk_test@example.com'

// The demo logins the README gives (3.27), when this stack has them.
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
  resetRateLimits()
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

// An approved Organizer (14-03): signed in once, applies through the real form when this stack has not seen them, and is
// approved by SQL.
setup('sign the Organizer in, approve them and keep the session', async ({ page }) => {
  await ensureUser(organizerEmail, 'E2E')
  await page.goto('/')
  await clerk.signIn({ page, emailAddress: organizerEmail })
  await page.goto('/organizer/apply')
  const send = page.getByRole('button', { name: 'Send application' })
  const done = page.getByRole('heading', { level: 1, name: 'Sell tickets on Rowlight' })
  await expect(done).toBeVisible()
  if (await send.isVisible()) {
    await apply(page)
    await expect(page.getByText('We’ll email you as soon as there is an answer.')).toBeVisible()
  }
  decideProfile(organizerEmail, 'approved')
  await page.goto('/organizer/shows')
  await expect(page.getByRole('heading', { level: 1, name: 'Your shows' })).toBeVisible()
  await page.context().storageState({ path: 'playwright/.clerk/organizer.json' })
})
