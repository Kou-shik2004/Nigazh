import { render } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { accountsReadMe } from '@/client/sdk.gen'
import { ApiAuth } from '@/components/api-auth'
import { configureApi } from '@/lib/api'
import { queryClient } from '@/lib/query-client'
import { worker } from '@/test/worker'

type Emission = { session?: unknown }

// Clerk's own script cannot be loaded in a test, so its SDK is replaced at the edge: `useClerk` hands back this object,
// shaped like the part of Clerk's instance that `ApiAuth` reads.
const clerk = vi.hoisted(() => {
  const listeners = new Set<(emission: unknown) => void>()
  return {
    session: null as {
      getToken: (options?: { skipCache?: boolean }) => Promise<string | null>
    } | null,
    signOut: (_options: { redirectUrl: string }) => Promise.resolve(),
    addListener: (callback: (emission: unknown) => void) => {
      listeners.add(callback)
      return () => {
        listeners.delete(callback)
      }
    },
    emit: (emission: Emission) => listeners.forEach((callback) => callback(emission)),
    listenerCount: () => listeners.size,
  }
})

vi.mock('@clerk/react', () => ({ useClerk: () => clerk }))

const unauthorized = {
  code: 'UNAUTHORIZED',
  message: 'Please sign in again',
  status: 401,
  override: false,
  errors: [],
}

beforeEach(() => {
  configureApi()
  queryClient.clear()
  clerk.session = null
  window.history.replaceState(null, '', '/shows')
})

describe('ApiAuth', () => {
  it('gives the signed-in session token to every call', async () => {
    clerk.session = { getToken: () => Promise.resolve('session-token') }
    const seen: Array<string | null> = []
    worker.use(
      http.get('/api/v1/me', ({ request }) => {
        seen.push(request.headers.get('Authorization'))
        return HttpResponse.json({})
      }),
    )
    render(<ApiAuth />)

    await accountsReadMe()

    expect(seen).toEqual(['Bearer session-token'])
  })

  it('sends no token while Clerk has no session', async () => {
    const seen: Array<string | null> = []
    worker.use(
      http.get('/api/v1/me', ({ request }) => {
        seen.push(request.headers.get('Authorization'))
        return HttpResponse.json({})
      }),
    )
    render(<ApiAuth />)

    await accountsReadMe()

    expect(seen).toEqual([null])
  })

  // The adapter's two Clerk calls, as Clerk spells them: the session's `getToken` with `skipCache`, and `signOut` with
  // an object that has the page to go to.
  it('asks the session for a fresh token after a 401, and signs out with the sign-in URL after a second', async () => {
    const getToken = vi.fn<(options?: { skipCache?: boolean }) => Promise<string | null>>(
      (options) => Promise.resolve(options?.skipCache ? 'fresh-token' : 'stale-token'),
    )
    const signOut = vi.fn<(options: { redirectUrl: string }) => Promise<void>>(() =>
      Promise.resolve(),
    )
    clerk.session = { getToken }
    clerk.signOut = signOut
    worker.use(http.get('/api/v1/me', () => HttpResponse.json(unauthorized, { status: 401 })))
    render(<ApiAuth />)

    await accountsReadMe().catch(() => undefined)

    expect(getToken.mock.calls).toEqual([[undefined], [{ skipCache: true }]])
    expect(signOut).toHaveBeenCalledTimes(1)
    expect(signOut).toHaveBeenCalledWith({ redirectUrl: '/sign-in?redirect_url=%2Fshows' })
  })

  it('empties the cache when Clerk reports that the session ended', () => {
    queryClient.setQueryData(['somebody-elses', 'data'], { secret: true })
    render(<ApiAuth />)

    clerk.emit({ session: { id: 'sess_1' } })
    clerk.emit({ session: null })

    expect(queryClient.getQueryCache().getAll()).toEqual([])
  })

  it('stops listening when it is taken off the page', () => {
    const { unmount } = render(<ApiAuth />)
    expect(clerk.listenerCount()).toBe(1)

    unmount()

    expect(clerk.listenerCount()).toBe(0)
  })
})
