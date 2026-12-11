import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { organizersApply } from '@/client/sdk.gen'
import { accountsReadMe } from '@/client/sdk.gen'
import { configureApi, connectClerk } from '@/lib/api'
import { ApiError } from '@/lib/errors'
import { queryClient } from '@/lib/query-client'
import { worker } from '@/test/worker'

const me = { id: 'f0a1', role: 'buyer' }
const unauthorized = {
  code: 'UNAUTHORIZED',
  message: 'Please sign in again',
  status: 401,
  override: false,
  errors: [],
}

type Emission = { session?: unknown }

// Clerk, as far as lib/api.ts uses it. The cached token is one the server has stopped accepting; a fresh one works.
function fakeClerk(cached: string | null = 'stale-token') {
  const listeners = new Set<(emission: Emission) => void>()
  return {
    getToken: vi.fn<(options?: { skipCache?: boolean }) => Promise<string | null>>((options) =>
      Promise.resolve(options?.skipCache ? 'fresh-token' : cached),
    ),
    signOut: vi.fn<(redirectUrl: string) => Promise<void>>(() => Promise.resolve()),
    addListener: vi.fn<(callback: (emission: Emission) => void) => () => void>((callback) => {
      listeners.add(callback)
      return () => {
        listeners.delete(callback)
      }
    }),
    emit: (emission: Emission) => listeners.forEach((callback) => callback(emission)),
    listenerCount: () => listeners.size,
  }
}

// Clerk's calls are network round trips. A fake that answers at once would let each request's 401 find the shared call
// already finished, so a test that needs "at the same moment" holds the answer until it lets go.
function deferred() {
  let release: () => void = () => undefined
  const promise = new Promise<void>((resolve) => {
    release = resolve
  })
  return { promise, release }
}
const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))

const freshTokenCalls = (clerk: ReturnType<typeof fakeClerk>) =>
  clerk.getToken.mock.calls.filter(([options]) => options?.skipCache)

// The server accepts one token and refuses every other with the API's real 401 body. Returns what it saw.
function serverAccepting(token: string) {
  const seen: Array<string | null> = []
  worker.use(
    http.get('/api/v1/me', ({ request }) => {
      const authorization = request.headers.get('Authorization')
      seen.push(authorization)
      return authorization === `Bearer ${token}`
        ? HttpResponse.json(me)
        : HttpResponse.json(unauthorized, { status: 401 })
    }),
  )
  return seen
}

let disconnect: () => void = () => undefined
function connect(clerk: ReturnType<typeof fakeClerk>) {
  disconnect = connectClerk(clerk)
}

beforeEach(() => {
  configureApi()
  queryClient.clear()
  window.history.replaceState(null, '', '/shows?city=Pune')
})
afterEach(() => {
  disconnect()
  disconnect = () => undefined
})

describe('the token on each request', () => {
  it('sends the token Clerk gives at that moment, a new one for each request', async () => {
    const clerk = fakeClerk()
    clerk.getToken.mockResolvedValueOnce('token-one').mockResolvedValueOnce('token-two')
    const seen: Array<string | null> = []
    worker.use(
      http.get('/api/v1/me', ({ request }) => {
        seen.push(request.headers.get('Authorization'))
        return HttpResponse.json(me)
      }),
    )
    connect(clerk)

    await accountsReadMe()
    await accountsReadMe()

    expect(seen).toEqual(['Bearer token-one', 'Bearer token-two'])
  })

  it('sends no Authorization header when Clerk has no token', async () => {
    const clerk = fakeClerk(null)
    const seen: Array<string | null> = []
    worker.use(
      http.get('/api/v1/me', ({ request }) => {
        seen.push(request.headers.get('Authorization'))
        return HttpResponse.json(me)
      }),
    )
    connect(clerk)

    await accountsReadMe()

    expect(seen).toEqual([null])
  })

  // Frontend design 3, E2: the token is Clerk's, kept by Clerk. Nothing of ours may write it down.
  it('writes no token to browser storage', async () => {
    const clerk = fakeClerk()
    serverAccepting('fresh-token')
    connect(clerk)

    await accountsReadMe()

    const stored = JSON.stringify([
      Object.entries(localStorage),
      Object.entries(sessionStorage),
      document.cookie,
    ])
    expect(stored).not.toContain('stale-token')
    expect(stored).not.toContain('fresh-token')
  })
})

describe('a 401', () => {
  it('shares one fresh token between requests that fail together, and sends each again once', async () => {
    const clerk = fakeClerk()
    const refreshing = deferred()
    clerk.getToken.mockImplementation((options) =>
      options?.skipCache
        ? refreshing.promise.then(() => 'fresh-token')
        : Promise.resolve('stale-token'),
    )
    const seen = serverAccepting('fresh-token')
    connect(clerk)

    const calls = Promise.all([accountsReadMe(), accountsReadMe(), accountsReadMe()])
    // The first 401 starts the refresh; the others fail while it is still going, then Clerk answers.
    await vi.waitFor(() => expect(freshTokenCalls(clerk)).toHaveLength(1))
    await sleep(100)
    refreshing.release()
    const answers = await calls

    expect(answers.map((answer) => answer.data)).toEqual([me, me, me])
    expect(freshTokenCalls(clerk)).toHaveLength(1)
    expect(seen).toEqual([
      ...Array<string>(3).fill('Bearer stale-token'),
      ...Array<string>(3).fill('Bearer fresh-token'),
    ])
    expect(clerk.signOut).not.toHaveBeenCalled()
  })

  it('asks for a new fresh token the next time requests fail, not the old one', async () => {
    const clerk = fakeClerk()
    serverAccepting('fresh-token')
    connect(clerk)

    await accountsReadMe()
    await accountsReadMe()

    expect(clerk.getToken.mock.calls.filter(([options]) => options?.skipCache)).toHaveLength(2)
  })

  it('signs out once, empties the cache and goes to sign-in when the fresh token is refused too', async () => {
    const clerk = fakeClerk()
    const signingOut = deferred()
    clerk.signOut.mockImplementation(() => signingOut.promise)
    const seen = serverAccepting('a-token-nobody-has')
    queryClient.setQueryData(['somebody-elses', 'data'], { secret: true })
    connect(clerk)

    const calls = Promise.all(
      [1, 2, 3].map(() => accountsReadMe().catch((error: unknown) => error)),
    )
    // The first second 401 starts the sign-out; the others fail while it is still going, then Clerk finishes.
    await vi.waitFor(() => expect(clerk.signOut).toHaveBeenCalledTimes(1))
    await sleep(100)
    signingOut.release()
    const errors = await calls

    for (const error of errors) {
      expect(error).toBeInstanceOf(ApiError)
      expect(error).toMatchObject({ status: 401, code: 'UNAUTHORIZED' })
    }
    // Each request is sent twice: once with the cached token, once with the fresh one.
    expect(seen).toHaveLength(6)
    expect(clerk.signOut).toHaveBeenCalledTimes(1)
    expect(clerk.signOut).toHaveBeenCalledWith('/sign-in?redirect_url=%2Fshows%3Fcity%3DPune')
    expect(queryClient.getQueryCache().getAll()).toEqual([])
  })

  it('sends a change again with the same method and body', async () => {
    const clerk = fakeClerk()
    const bodies: string[] = []
    worker.use(
      http.put('/api/v1/organizer/profile', async ({ request }) => {
        bodies.push(await request.text())
        return request.headers.get('Authorization') === 'Bearer fresh-token'
          ? HttpResponse.json({ status: 'pending' })
          : HttpResponse.json(unauthorized, { status: 401 })
      }),
    )
    connect(clerk)
    const body = { organizationName: 'Night Owls', phone: '+91 98765 43210', about: 'Club nights' }

    const answer = await organizersApply({ body })

    expect(answer.data).toEqual({ status: 'pending' })
    expect(bodies).toEqual([JSON.stringify(body), JSON.stringify(body)])
  })

  it('turns an error of the second try into an ApiError', async () => {
    const clerk = fakeClerk()
    let calls = 0
    worker.use(
      http.get('/api/v1/me', () => {
        calls += 1
        return calls === 1
          ? HttpResponse.json(unauthorized, { status: 401 })
          : HttpResponse.json(
              {
                code: 'SERVICE_BUSY',
                message: 'We are very busy right now. Please try again in a moment.',
                status: 503,
                override: false,
                errors: [],
              },
              { status: 503, headers: { 'Retry-After': '5' } },
            )
      }),
    )
    connect(clerk)

    const error = await accountsReadMe().catch((failure: unknown) => failure)

    expect(error).toMatchObject({ status: 503, code: 'SERVICE_BUSY', retryAfter: 5 })
    expect(clerk.signOut).not.toHaveBeenCalled()
  })

  // The first answer was a 401, the second try never got an answer: that is the network's failure, not a 401 to show.
  it('leaves a network failure of the second try as the plain TypeError', async () => {
    const clerk = fakeClerk()
    let calls = 0
    worker.use(
      http.get('/api/v1/me', () => {
        calls += 1
        return calls === 1 ? HttpResponse.json(unauthorized, { status: 401 }) : HttpResponse.error()
      }),
    )
    connect(clerk)

    const error = await accountsReadMe().catch((failure: unknown) => failure)

    expect(error).toBeInstanceOf(TypeError)
    expect(error).not.toBeInstanceOf(ApiError)
    expect(clerk.signOut).not.toHaveBeenCalled()
  })

  // Frontend design 3, E3: a request sent with no token is never retried; a fresh token cannot help a signed-out page.
  it('goes straight to sign-in, with no retry, when the request had no token', async () => {
    const clerk = fakeClerk(null)
    const seen = serverAccepting('fresh-token')
    connect(clerk)

    const error = await accountsReadMe().catch((failure: unknown) => failure)

    expect(error).toMatchObject({ status: 401 })
    expect(seen).toEqual([null])
    expect(clerk.getToken.mock.calls.filter(([options]) => options?.skipCache)).toHaveLength(0)
    expect(clerk.signOut).toHaveBeenCalledTimes(1)
  })

  // Clerk itself can be unreachable. The person's data must still go, the caller must hear about it, and a later try must
  // not find a sign-out "still running".
  it('still empties the cache when Clerk cannot sign out, and signs out again the next time', async () => {
    const clerk = fakeClerk(null)
    clerk.signOut.mockRejectedValueOnce(new TypeError('Failed to fetch'))
    serverAccepting('fresh-token')
    queryClient.setQueryData(['somebody-elses', 'data'], { secret: true })
    connect(clerk)

    const first = await accountsReadMe().catch((failure: unknown) => failure)

    expect(first).toBeInstanceOf(TypeError)
    expect(queryClient.getQueryCache().getAll()).toEqual([])

    await accountsReadMe().catch(() => undefined)

    expect(clerk.signOut).toHaveBeenCalledTimes(2)
  })

  it('signs out without a second try when Clerk has no fresh token either', async () => {
    const clerk = fakeClerk()
    clerk.getToken.mockImplementation((options) =>
      Promise.resolve(options?.skipCache ? null : 'stale-token'),
    )
    const seen = serverAccepting('fresh-token')
    connect(clerk)

    await accountsReadMe().catch(() => undefined)

    expect(seen).toEqual(['Bearer stale-token'])
    expect(clerk.signOut).toHaveBeenCalledTimes(1)
  })

  it.each([403, 500])('does nothing about a %i', async (status) => {
    const clerk = fakeClerk()
    let calls = 0
    worker.use(
      http.get('/api/v1/me', () => {
        calls += 1
        return HttpResponse.json(
          { code: 'SOME_CODE', message: 'm', status, override: false, errors: [] },
          { status },
        )
      }),
    )
    connect(clerk)

    await accountsReadMe().catch(() => undefined)

    expect(calls).toBe(1)
    expect(clerk.signOut).not.toHaveBeenCalled()
    expect(clerk.getToken.mock.calls.filter(([options]) => options?.skipCache)).toHaveLength(0)
  })

  it('is only an ApiError while no Clerk is connected', async () => {
    serverAccepting('fresh-token')

    const error = await accountsReadMe().catch((failure: unknown) => failure)

    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({ status: 401 })
  })
})

describe('the end of a session, in any tab', () => {
  it('empties the cache when the session goes from signed in to none', () => {
    const clerk = fakeClerk()
    queryClient.setQueryData(['somebody-elses', 'data'], { secret: true })
    connect(clerk)

    clerk.emit({ session: { id: 'sess_1' } })
    expect(queryClient.getQueryCache().getAll()).toHaveLength(1)
    clerk.emit({ session: null })

    expect(queryClient.getQueryCache().getAll()).toEqual([])
  })

  it('does not empty the cache for a page that was never signed in', () => {
    const clerk = fakeClerk()
    queryClient.setQueryData(['public', 'data'], { shows: [] })
    connect(clerk)

    clerk.emit({ session: null })
    clerk.emit({ session: undefined })

    expect(queryClient.getQueryCache().getAll()).toHaveLength(1)
  })

  it('counts a session that is gone as none whatever shape Clerk reports', () => {
    const clerk = fakeClerk()
    queryClient.setQueryData(['somebody-elses', 'data'], { secret: true })
    connect(clerk)

    clerk.emit({ session: { id: 'sess_1' } })
    clerk.emit({ session: undefined })

    expect(queryClient.getQueryCache().getAll()).toEqual([])
  })

  it('stops listening when it is disconnected', () => {
    const clerk = fakeClerk()
    queryClient.setQueryData(['somebody-elses', 'data'], { secret: true })
    connect(clerk)
    clerk.emit({ session: { id: 'sess_1' } })

    disconnect()
    clerk.emit({ session: null })

    expect(clerk.listenerCount()).toBe(0)
    expect(queryClient.getQueryCache().getAll()).toHaveLength(1)
  })
})
