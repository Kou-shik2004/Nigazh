import type { Page } from '@playwright/test'

export const organizerEmail = 'e2e-organizer+clerk_test@example.com'

// Fills and sends the apply form of the page that is open.
export async function apply(page: Page) {
  await page.getByRole('textbox', { name: 'Organization name' }).fill('E2E Live')
  await page.getByRole('textbox', { name: 'Phone' }).fill('+91 98765 43210')
  await page.getByRole('textbox', { name: 'About your organization' }).fill('Browser tests.')
  await page.getByRole('button', { name: 'Send application' }).click()
}
