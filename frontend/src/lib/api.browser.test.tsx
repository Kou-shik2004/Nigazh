import { QueryClient } from '@tanstack/react-query'
import { http, HttpResponse } from 'msw'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { accountsReadMeOptions } from '@/client/@tanstack/react-query.gen'
import { accountsReadMe } from '@/client/sdk.gen'
import type { ErrorBody } from '@/client/types.gen'
import { configureApi, serverClockOffset } from '@/lib/api'
import { ApiError } from '@/lib/errors'
import { worker } from '@/test/worker'

// The body of a real 401 from the API (`GET /api/v1/me` without a valid token).
const unauthorized = {
  code: 'UNAUTHORIZED',
  message: 'Please sign in again',
  status: 401,
  override: false,
  errors: [],
}

describe('the generated client, configured once', () => {
  // D18: one origin. A call to another host would need CORS, and the CSP's `connect-src 'self'` would refuse it.
  it('sends a generated call to the page own origin, at /api/v1/me', async () => {
    configureApi()
    let seen = ''
    worker.use(
      http.get('/api/v1/me', ({ request }) => {
        seen = request.url
        return HttpResponse.json({})
      }),
    )

    await accountsReadMe()

    const url = new URL(seen)
    expect(url.origin).toBe(window.location.origin)
    expect(url.pathname).toBe('/api/v1/me')
  })

  it('reads through the generated query options on the same path', async () => {
    configureApi()
    worker.use(http.get('/api/v1/me', () => HttpResponse.json({ role: 'buyer' })))

    const data = await new QueryClient().fetchQuery(accountsReadMeOptions())

    expect(data).toEqual({ role: 'buyer' })
  })

  // `throwOnError: true` in the client config: a direct SDK call (the 401 retry of 04-06) throws like the query
  // options do. Without it the call would resolve with `{ error }` and the caller would read it as success.
  it('throws the error body when a direct call is answered with an error', async () => {
    configureApi()
    worker.use(http.get('/api/v1/me', () => HttpResponse.json(unauthorized, { status: 401 })))

    await expect(accountsReadMe()).rejects.toMatchObject({ code: 'UNAUTHORIZED', status: 401 })
  })
})

// The body of a real 400 from `PUT /organizer/profile` with two bad fields.
const validationFailed = {
  code: 'VALIDATION_FAILED',
  message: 'Some fields are not valid',
  status: 400,
  override: false,
  errors: [
    { field: 'displayName', error: 'Field required' },
    { field: 'city', error: 'String should have at most 100 characters' },
  ],
}

async function failureOf(answer: () => Response): Promise<unknown> {
  configureApi()
  worker.use(http.get('/api/v1/me', answer))
  return accountsReadMe().then(
    () => {
      throw new Error('the call did not fail')
    },
    (error: unknown) => error,
  )
}

describe('an error answer', () => {
  it('becomes an ApiError with the status, code, message, field errors and request ID', async () => {
    const error = await failureOf(() =>
      HttpResponse.json(validationFailed, { status: 400, headers: { 'X-Request-ID': 'req-7f3a' } }),
    )

    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({
      status: 400,
      code: 'VALIDATION_FAILED',
      message: 'Some fields are not valid',
      errors: [
        { field: 'displayName', error: 'Field required' },
        { field: 'city', error: 'String should have at most 100 characters' },
      ],
      requestId: 'req-7f3a',
      retryAfter: null,
    })
  })

  // `ErrorBody` is the type the generated client gives every failing call (frontend design 3). An ApiError has all its
  // fields, so reading `error.action` through that type is true at run time too.
  it('carries the override flag and the action of the API body', async () => {
    const action = { type: 'redirect', message: 'Sign in again', value: '/sign-in' }
    const error = await failureOf(() =>
      HttpResponse.json({ ...unauthorized, override: true, action }, { status: 401 }),
    )

    if (!(error instanceof ApiError)) throw new Error('the call did not fail with an ApiError')
    const body: ErrorBody = error
    expect(body.override).toBe(true)
    expect(body.action).toEqual(action)
  })

  // The status of the answer is the truth; the `status` in a body is only a copy a proxy or a bug could get wrong.
  it('takes the status from the HTTP answer, not from the body', async () => {
    const error = await failureOf(() =>
      HttpResponse.json({ ...unauthorized, status: 200 }, { status: 401 }),
    )

    expect(error).toMatchObject({ status: 401, code: 'UNAUTHORIZED' })
  })

  // The 503 body of a real "back soon" answer (low-level 5), with the header the API sends in seconds.
  const unavailable = {
    code: 'SERVICE_UNAVAILABLE',
    message: 'We will be back in a few minutes',
    status: 503,
    override: false,
    errors: [],
  }

  it.each([
    ['30', 30],
    ['0', 0],
    ['5', 5],
    ['soon', null],
    ['', null],
    ['-3', null],
    ['1.5', null],
    // A date is valid HTTP, but this API only sends seconds, and a date would need the clock offset.
    ['Wed, 21 Oct 2026 07:28:00 GMT', null],
  ])('reads Retry-After %j as %j', async (header, seconds) => {
    const error = await failureOf(() =>
      HttpResponse.json(unavailable, { status: 503, headers: { 'Retry-After': header } }),
    )

    expect(error).toMatchObject({ code: 'SERVICE_UNAVAILABLE', retryAfter: seconds })
  })

  // A proxy in front of the API (Nginx, CloudFront) can answer with its own page; the shape of low-level 5 is not there.
  it.each([
    ['a proxy page', () => HttpResponse.text('<html>Bad Gateway</html>', { status: 502 }), 502],
    [
      'a body with another shape',
      () => HttpResponse.json({ detail: 'Not Found' }, { status: 404 }),
      404,
    ],
    ['an empty body', () => new HttpResponse(null, { status: 503 }), 503],
  ])('still gives an ApiError for %s, with a text of our own', async (_name, answer, status) => {
    const error = await failureOf(() => {
      const response = answer()
      response.headers.set('X-Request-ID', 'req-edge-1')
      return response
    })

    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({
      status,
      code: 'UNEXPECTED_RESPONSE',
      message: 'Something went wrong. Please try again.',
      errors: [],
      override: false,
      action: null,
      requestId: 'req-edge-1',
      retryAfter: null,
    })
  })

  // A call that never got an answer is not an API error: the page must tell "offline" from "refused".
  it('leaves a network failure as the plain TypeError fetch threw', async () => {
    const error = await failureOf(() => HttpResponse.error())

    expect(error).toBeInstanceOf(TypeError)
    expect(error).not.toBeInstanceOf(ApiError)
  })

  // The answer was fine (200); its body could not be read. That is a bug on our side, not an answer to show.
  it('leaves a 200 answer with a broken body as the parse error', async () => {
    const error = await failureOf(
      () =>
        new HttpResponse('{"id": ', {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
    )

    expect(error).toBeInstanceOf(SyntaxError)
    expect(error).not.toBeInstanceOf(ApiError)
  })
})

// Countdowns use the server's time (frontend design 6): the offset is the server's clock minus the browser's, from the
// `Date` header of the last answer. The browser's clock is frozen so the offset is exact.
describe('the server clock offset', () => {
  afterEach(() => vi.useRealTimers())

  const browserNow = new Date('2026-11-22T10:00:00Z')

  async function answer(headers: Record<string, string>, status = 200) {
    configureApi()
    worker.use(
      http.get('/api/v1/me', () =>
        status === 200
          ? HttpResponse.json({}, { headers })
          : HttpResponse.json(unauthorized, { status, headers }),
      ),
    )
    await accountsReadMe().catch(() => undefined)
  }

  it('is the server minus the browser, in milliseconds', async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(browserNow)

    await answer({ Date: 'Sun, 22 Nov 2026 10:01:30 GMT' })

    expect(serverClockOffset()).toBe(90_000)
  })

  it('is negative when the browser is ahead', async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(browserNow)

    await answer({ Date: 'Sun, 22 Nov 2026 09:59:15 GMT' })

    expect(serverClockOffset()).toBe(-45_000)
  })

  it('follows the last answer', async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(browserNow)

    await answer({ Date: 'Sun, 22 Nov 2026 10:01:30 GMT' })
    await answer({ Date: 'Sun, 22 Nov 2026 10:00:07 GMT' })

    expect(serverClockOffset()).toBe(7_000)
  })

  it.each([
    ['no Date header', {}],
    ['a Date header that is not a date', { Date: 'yesterday-ish' }],
  ])('keeps the last value when an answer has %s', async (_name, headers) => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(browserNow)
    await answer({ Date: 'Sun, 22 Nov 2026 10:02:00 GMT' })

    await answer(headers)

    expect(serverClockOffset()).toBe(120_000)
  })

  // The header is on every answer, and the offset matters most when the API is failing (a countdown on a busy page).
  it('is also set by an error answer', async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(browserNow)

    await answer({ Date: 'Sun, 22 Nov 2026 10:00:20 GMT' }, 401)

    expect(serverClockOffset()).toBe(20_000)
  })
})
