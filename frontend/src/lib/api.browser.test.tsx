import { QueryClient } from '@tanstack/react-query'
import { http, HttpResponse } from 'msw'
import { describe, expect, it } from 'vitest'

import { accountsReadMeOptions } from '@/client/@tanstack/react-query.gen'
import { accountsReadMe } from '@/client/sdk.gen'
import { configureApi } from '@/lib/api'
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
