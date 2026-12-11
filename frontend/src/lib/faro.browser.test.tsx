import { createMemoryHistory } from '@tanstack/react-router'
import { http, HttpResponse } from 'msw'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'

import { showsBrowseShows, showsReadShow } from '@/client/sdk.gen'
import type { Env } from '@/env'
import { configureApi } from '@/lib/api'
import { faroStarted, startFaro } from '@/lib/faro'
import { createQueryClient } from '@/lib/query-client'
import { createAppRouter } from '@/router'
import { worker } from '@/test/worker'

const receiver = 'http://localhost:12347/collect'
const env: Env = {
  VITE_ENVIRONMENT: 'development',
  VITE_CLERK_PUBLISHABLE_KEY: 'pk_test_example-not-a-real-key',
  VITE_TURNSTILE_SITE_KEY: '1x00000000000000000000AA',
  VITE_SITE_URL: 'http://localhost:5173',
  VITE_FARO_URL: receiver,
}
const showId = '8f14e45f-ceea-467f-a1d6-2a0c9b3e7d11'
// A W3C trace context header: version 00, a trace ID, a span ID, "sampled" (the format's own spec).
const traceparent = /^00-[0-9a-f]{32}-[0-9a-f]{16}-01$/

// What Faro sent to its receiver: the real SDK and its real transport, answered inside the page.
type Sent = {
  meta: { page?: { url?: string }; app?: { name?: string }; user?: unknown }
  events?: { name: string; attributes?: Record<string, string> }[]
  exceptions?: { value: string }[]
  traces?: unknown
}
let sent: Sent[] = []

const events = (name: string) =>
  sent.flatMap((body) => body.events ?? []).filter((event) => event.name === name)
const everything = () => JSON.stringify(sent)

// Faro is one per page and patches `fetch` once, so it starts once for the file.
beforeAll(() => {
  configureApi()
  const router = createAppRouter({
    queryClient: createQueryClient(),
    history: createMemoryHistory(),
  })
  startFaro(env, router)
})

beforeEach(() => {
  sent = []
  worker.use(
    http.post(receiver, async ({ request }) => {
      sent.push((await request.json()) as Sent)
      return new HttpResponse(null, { status: 202 })
    }),
  )
})

const refusal = (status: number, code: string) =>
  HttpResponse.json({ code, message: 'refused', status, override: false, errors: [] }, { status })

// An uncaught error, as the browser hands it to `window.onerror`. Throwing one for real would fail the test run too.
async function crash(message: string) {
  await faroStarted()
  window.onerror?.(
    `Error: ${message}`,
    `${location.origin}/assets/app.js`,
    1,
    1,
    new Error(message),
  )
}

describe('traceparent', () => {
  // The first test of the file, made before the SDK has arrived: the call waits for it.
  it('goes on the first API call, made while Faro is still loading', async () => {
    let header: string | null = null
    worker.use(
      http.get('/api/v1/shows', ({ request }) => {
        header = request.headers.get('traceparent')
        return HttpResponse.json({ data: [] })
      }),
    )

    await showsBrowseShows()

    expect(header).toMatch(traceparent)
  })

  it.each([
    ['another origin', 'https://clerk.example.invalid/api/v1/client'],
    ['a path of ours that is not the API', `${location.origin}/assets/app.js`],
  ])('does not go to %s', async (_name, url) => {
    let seen = false
    let header: string | null = 'not asked'
    worker.use(
      http.get(url, ({ request }) => {
        seen = true
        header = request.headers.get('traceparent')
        return new HttpResponse('ok')
      }),
    )

    await faroStarted()
    await fetch(url)

    expect(seen).toBe(true)
    expect(header).toBeNull()
  })
})

describe('what Faro sends', () => {
  it('names an API call by its path template, with no query and no ID', async () => {
    worker.use(http.get('/api/v1/shows/:id', () => HttpResponse.json({})))

    await showsReadShow({ path: { showId }, query: { q: 'secretword' } } as never)

    await vi.waitFor(() => expect(events('faro.tracing.fetch')).not.toHaveLength(0), 5000)
    await vi.waitFor(() => expect(sent.some((body) => body.traces)).toBe(true), 5000)
    expect(everything()).toContain(`${location.origin}/api/v1/shows/{id}`)
    expect(everything()).not.toContain(showId)
    expect(everything()).not.toContain('secretword')
  })

  it.each([
    ['/sign-in/factor-one?redirect_url=%2Fshows&email=a%40example.com', '/sign-in/$'],
    ['/privacy?from=footer', '/privacy'],
    ['/shows#top', '/shows'],
    [`/bookings/${showId}`, '/bookings/$bookingId'],
    [`/nowhere/${showId}`, '/(not-found)'],
  ])('names the page %s as %s', async (address, template) => {
    const before = location.href
    history.replaceState(null, '', address)

    await crash(`on ${template}`)
    history.replaceState(null, '', before)

    await vi.waitFor(() => expect(sent.some((body) => body.exceptions)).toBe(true), 5000)
    expect(sent.find((body) => body.exceptions)?.meta.page?.url).toBe(
      `${location.origin}${template}`,
    )
  })

  it('takes an email address, an ID and a query out of an error text', async () => {
    await crash(`no row for a.buyer+1@example.com at /api/v1/bookings/${showId}?token=abc123`)

    await vi.waitFor(() => expect(sent.some((body) => body.exceptions)).toBe(true), 5000)
    expect(sent.flatMap((body) => body.exceptions ?? [])[0]?.value).toBe(
      'no row for {email} at /api/v1/bookings/{id}',
    )
  })
})

describe('what a search or Clerk could leave behind', () => {
  it.each([
    [
      'a query with brackets',
      'failed at /api/v1/shows?text=tom%20(secret)%20it%27s now',
      'failed at /api/v1/shows now',
    ],
    [
      'Clerk’s session and user IDs',
      'no session sess_2abcDEFghiJKLmnoPQRstuVWXyz of user_2zyxWVUtsrQPOnmlKJIhgfEDCba',
      'no session {id} of {id}',
    ],
  ])('takes %s out of an error text', async (_name, message, clean) => {
    await crash(message)

    await vi.waitFor(() => expect(sent.some((body) => body.exceptions)).toBe(true), 5000)
    expect(sent.flatMap((body) => body.exceptions ?? [])[0]?.value).toBe(clean)
  })
})

describe('the errors Sentry drops', () => {
  it.each([
    [404, 'SHOW_NOT_FOUND'],
    [503, 'SERVICE_BUSY'],
  ])('counts every %i %s', async (status, code) => {
    worker.use(http.get('/api/v1/shows', () => refusal(status, code)))

    await expect(showsBrowseShows()).rejects.toMatchObject({ status })
    await expect(showsBrowseShows()).rejects.toMatchObject({ status })

    await vi.waitFor(() => expect(events('api_error_expected')).toHaveLength(2), 5000)
    expect(events('api_error_expected').map((event) => event.attributes)).toEqual([
      { status: String(status), code },
      { status: String(status), code },
    ])
  })

  it('counts a request that got no answer', async () => {
    worker.use(http.get('/api/v1/shows', () => HttpResponse.error()))

    await expect(showsBrowseShows()).rejects.toThrow(TypeError)

    await vi.waitFor(() => expect(events('api_error_expected')).toHaveLength(1), 5000)
    expect(events('api_error_expected')[0]?.attributes).toEqual({ status: '0', code: 'OFFLINE' })
  })

  it('does not count a bug, which is Sentry’s', async () => {
    worker.use(http.get('/api/v1/shows', () => refusal(500, 'INTERNAL_SERVER_ERROR')))

    await expect(showsBrowseShows()).rejects.toMatchObject({ status: 500 })

    // The call's own span event arrives, so the batch that would hold a count has been sent.
    await vi.waitFor(() => expect(events('faro.tracing.fetch')).not.toHaveLength(0), 5000)
    expect(events('api_error_expected')).toEqual([])
  })
})
