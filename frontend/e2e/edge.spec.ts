import { expect } from '@playwright/test'

import { test } from './test'

// What Nginx does the way CloudFront will (frontend design 10, E14, and design 7, E9): the page rewrite, the split between
// pages and `/api`, and the headers of each. Every expected value is written here by hand from the design, never read
// from `compose/edge/`. The production policy also has `upgrade-insecure-requests`; the test edge is plain HTTP and leaves it
// out (`compose/edge/headers.conf`).
const pageHeaders = {
  'content-security-policy':
    "default-src 'self'; script-src 'self' https://*.clerk.accounts.dev https://*.protect.clerk.com https://challenges.cloudflare.com https://checkout.razorpay.com https://cdn.razorpay.com/static/cx/razorpay-risk-detection/; style-src 'self' 'unsafe-inline'; img-src 'self' data: https://img.clerk.com http://127.0.0.1:8333; font-src 'self'; connect-src 'self' https://*.clerk.accounts.dev https://*.protect.clerk.com:* https://lumberjack.razorpay.com http://localhost:12347; frame-src https://challenges.cloudflare.com https://*.protect.clerk.com https://api.razorpay.com https://checkout.razorpay.com; worker-src 'self' blob:; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
  'strict-transport-security': 'max-age=31536000',
  'x-content-type-options': 'nosniff',
  'referrer-policy': 'strict-origin-when-cross-origin',
  'permissions-policy':
    'accelerometer=(), camera=(), geolocation=(), gyroscope=(), magnetometer=(), microphone=(), usb=()',
  'cross-origin-resource-policy': 'same-origin',
  'cross-origin-opener-policy': 'same-origin-allow-popups',
  'x-robots-tag': 'noindex',
  server: 'nginx',
}

test.describe('a page path', () => {
  for (const path of [
    '/',
    '/shows',
    '/privacy',
    '/sign-in/factor-one',
    '/no/such/page',
    '/a.b/c',
  ]) {
    test(`${path} gets the app, with the page headers`, async ({ request }) => {
      const response = await request.get(path)

      expect(response.status()).toBe(200)
      expect(response.headers()['content-type']).toBe('text/html')
      expect(await response.text()).toContain('<div id="root">')
      expect(response.headers()).toMatchObject({ ...pageHeaders, 'cache-control': 'no-cache' })
    })
  }

  test('an unknown one is the app’s own not-found page', async ({ page }) => {
    await page.goto('/no/such/page')

    await expect(
      page.getByRole('heading', { level: 1, name: 'We could not find this page' }),
    ).toBeVisible()
  })
})

test.describe('a file', () => {
  test('a hashed one is kept a year, with the page headers', async ({ request }) => {
    const home = await (await request.get('/')).text()
    const script = /src="(\/assets\/[^"]+\.js)"/.exec(home)?.[1]
    expect(script, 'index.html names a script in /assets/').toBeTruthy()

    const response = await request.get(script ?? '')

    expect(response.status()).toBe(200)
    expect(response.headers()).toMatchObject({
      ...pageHeaders,
      'cache-control': 'public, max-age=31536000, immutable',
    })
  })

  test('a root file is never kept without asking', async ({ request }) => {
    const response = await request.get('/robots.txt')

    expect(response.status()).toBe(200)
    expect(response.headers()).toMatchObject({ ...pageHeaders, 'cache-control': 'no-cache' })
  })

  // CloudFront's Function rewrites paths with no dot only: a lost script is a 404, never HTML that the browser would run.
  for (const path of ['/missing.js', '/assets/missing.js']) {
    test(`a missing one (${path}) is a 404 with the page headers and no cache time`, async ({
      request,
    }) => {
      const response = await request.get(path)

      expect(response.status()).toBe(404)
      expect(response.headers()).toMatchObject(pageHeaders)
      expect(response.headers()['cache-control']).toBeUndefined()
    })
  }
})

test.describe('the API path', () => {
  test('an unknown /api path still gets the API’s JSON 404, not the page', async ({ request }) => {
    const response = await request.get('/api/v1/nope')

    expect(response.status()).toBe(404)
    expect(response.headers()['content-type']).toBe('application/json')
    expect(await response.json()).toEqual({
      code: 'NOT_FOUND',
      message: 'Not Found',
      status: 404,
      override: false,
      errors: [],
    })
  })

  // 3.24: an API answer keeps the backend's headers: the CSP is `frame-ancestors 'none'` only, and the page's headers
  // (the long CSP, `X-Robots-Tag`) are not added to it.
  test('keeps the backend’s own headers', async ({ request }) => {
    const response = await request.get('/api/health')
    const headers = response.headers()

    expect(response.status()).toBe(200)
    expect(headers['content-security-policy']).toBe("frame-ancestors 'none'")
    expect(headers['cache-control']).toBe('no-store')
    expect(headers['permissions-policy']).toBe(
      'accelerometer=(), camera=(), geolocation=(), gyroscope=(), magnetometer=(), microphone=(), payment=(), usb=()',
    )
    expect(headers['cross-origin-resource-policy']).toBe('same-origin')
    expect(headers['x-robots-tag']).toBeUndefined()
  })
})

// The policy must let the app run: Clerk's script and its sign-in call come from `*.clerk.accounts.dev`. A browser reports
// each refusal as an event, in every engine; the page's own checks (axe, the Show list) would not see one.
test('the pages run under the policy without a violation', async ({ page }) => {
  const violations: string[] = []
  await page.exposeFunction('reportViolation', (text: string) => violations.push(text))
  await page.addInitScript(() => {
    document.addEventListener('securitypolicyviolation', (event) => {
      ;(window as unknown as { reportViolation: (text: string) => void }).reportViolation(
        `${event.violatedDirective} ${event.blockedURI}`,
      )
    })
  })

  await page.goto('/shows')
  await expect(page.getByRole('heading', { level: 1, name: 'Shows' })).toBeVisible()
  await page.goto('/privacy')
  await expect(page.getByRole('heading', { level: 1, name: 'Privacy notice' })).toBeVisible()

  expect(violations).toEqual([])
})
