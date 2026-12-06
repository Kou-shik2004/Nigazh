import AxeBuilder from '@axe-core/playwright'
import { expect, type Page } from '@playwright/test'

import { axeViolations, test } from './test'

// Frontend design 8, E10: WCAG 2.2 level AA by axe on every page, and no sideways scroll at the four supported widths.
// Each page names what shows when it is ready, so the check does not run on a loading screen. The pages the Buyer
// sees run with the saved session; the sign-in page needs a signed-out browser.
const signedOut = { cookies: [], origins: [] }

const pages: {
  name: string
  path: string
  ready: (page: Page) => Promise<void>
  signedOut?: boolean
}[] = [
  {
    name: 'sign-in',
    path: '/sign-in',
    signedOut: true,
    ready: (page) => expect(page.getByRole('textbox').first()).toBeVisible(),
  },
  {
    name: 'sign-up',
    path: '/sign-up',
    signedOut: true,
    ready: (page) => expect(page.getByRole('textbox').first()).toBeVisible(),
  },
  {
    name: 'Organizer sign-up',
    path: '/organizer/sign-up',
    signedOut: true,
    ready: (page) => expect(page.getByRole('textbox').first()).toBeVisible(),
  },
  {
    name: 'apply page',
    path: '/organizer/apply',
    ready: (page) => expect(page.getByRole('textbox', { name: 'Organization name' })).toBeVisible(),
  },
  {
    name: 'account page',
    path: '/account',
    ready: (page) => expect(page.locator('.cl-userProfile-root')).toBeVisible(),
  },
  {
    name: 'Show list',
    path: '/shows',
    ready: (page) => expect(page.getByRole('heading', { level: 1, name: 'Shows' })).toBeVisible(),
  },
  {
    name: 'privacy notice',
    path: '/privacy',
    ready: (page) =>
      expect(page.getByRole('heading', { level: 1, name: 'Privacy notice' })).toBeVisible(),
  },
  {
    name: 'terms',
    path: '/terms',
    ready: (page) =>
      expect(page.getByRole('heading', { level: 1, name: 'Terms of use' })).toBeVisible(),
  },
  {
    name: 'not-found page',
    path: '/no/such/page',
    ready: (page) =>
      expect(
        page.getByRole('heading', { level: 1, name: 'We could not find this page' }),
      ).toBeVisible(),
  },
]

for (const entry of pages) {
  test.describe(entry.name, () => {
    test.use(entry.signedOut ? { storageState: signedOut } : {})

    test('has no accessibility violation (WCAG 2.2 AA)', async ({ page }) => {
      await page.goto(entry.path)
      await entry.ready(page)

      // Clerk's development instance draws its own orange "Development mode" strip under the form (frontend design 10,
      // E15: "Clerk's development instance shows its own banner"). Its text has a contrast of 2.05, and it is Clerk's
      // markup, not ours. A production instance has no such strip, so this exclusion goes with the development keys.
      const violations = await axeViolations(
        page,
        new AxeBuilder({ page })
          .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
          .exclude('.cl-footer')
          // The same strip on Clerk's account page, which draws it in its side bar.
          .exclude('.cl-footerItem'),
      )

      expect(violations).toEqual([])
    })

    for (const width of [360, 768, 1280, 1920]) {
      test(`does not scroll sideways at ${width} px`, async ({ page }) => {
        await page.setViewportSize({ width, height: 900 })
        await page.goto(entry.path)
        await entry.ready(page)

        const overflow = await page.evaluate(
          () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
        )

        expect(overflow).toBe(0)
      })
    }
  })
}
