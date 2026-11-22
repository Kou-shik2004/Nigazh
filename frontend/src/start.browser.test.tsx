import { act, screen } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { client } from '@/client/client.gen'
import { accountsReadMe } from '@/client/sdk.gen'
import { queryClient } from '@/lib/query-client'
import { start } from '@/start'
import { meAnswer } from '@/test/answers'
import { fakeClerk } from '@/test/fake-clerk'
import { worker } from '@/test/worker'

vi.mock('@clerk/react', async () => (await import('@/test/fake-clerk')).fakeClerkModule)

const publishableKey = 'pk_test_example-not-a-real-key'

function putRootInPage(path = '/') {
  // The app reads the browser's address; the test page's own address is not a route of the app.
  window.history.replaceState(null, '', path)
  const root = document.createElement('div')
  document.body.replaceChildren(root)
  return root
}

describe('start', () => {
  beforeEach(() => {
    fakeClerk.reset()
    fakeClerk.set({ isSignedIn: true })
    queryClient.clear()
    worker.use(http.get('/api/v1/me', () => HttpResponse.json(meAnswer)))
    vi.stubEnv('VITE_ENVIRONMENT', 'development')
    vi.stubEnv('VITE_CLERK_PUBLISHABLE_KEY', publishableKey)
  })
  afterEach(() => {
    vi.unstubAllEnvs()
    document.body.replaceChildren()
  })

  it('renders the app when the settings are valid', async () => {
    start(putRootInPage())

    expect((await screen.findByRole('heading', { level: 1, name: 'Rowlight' })).textContent).toBe(
      'Rowlight',
    )
  })

  // The config is changed first, so the check cannot pass on what an earlier test left in the shared client.
  it('configures the API client before the first page asks it for anything', async () => {
    client.setConfig({ baseUrl: 'https://elsewhere.example', throwOnError: false })

    start(putRootInPage())

    await screen.findByRole('heading', { level: 1, name: 'Rowlight' })
    expect(client.getConfig()).toMatchObject({ baseUrl: '', throwOnError: true })
  })

  it('gives Clerk the publishable key of the settings', async () => {
    start(putRootInPage())

    await screen.findByRole('heading', { level: 1, name: 'Rowlight' })
    expect(fakeClerk.providerProps?.publishableKey).toBe(publishableKey)
  })

  // Clerk's own sign-out buttons (the account page, later) end on the sign-in page, as the 401 path does.
  it('sends a person who signs out through Clerk to the sign-in page', async () => {
    start(putRootInPage())

    await screen.findByRole('heading', { level: 1, name: 'Rowlight' })
    expect(fakeClerk.providerProps?.afterSignOutUrl).toBe('/sign-in')
  })

  // Clerk moves between its own steps, and to the page after sign-in, by calling these. Through the router, the page is
  // not loaded again and the query cache stays.
  it('lets Clerk move through the router, without loading the page again', async () => {
    start(putRootInPage())
    await screen.findByRole('heading', { level: 1, name: 'Rowlight' })
    const loadedBefore = performance.timeOrigin
    const { routerPush, routerReplace } = fakeClerk.providerProps as {
      routerPush: (to: string) => void
      routerReplace: (to: string) => void
    }

    act(() => routerPush('/sign-in/factor-one'))
    expect(await screen.findByText('The Clerk sign-in form')).toBeTruthy()
    expect(window.location.pathname).toBe('/sign-in/factor-one')

    act(() => routerReplace('/'))
    expect(await screen.findByRole('heading', { level: 1, name: 'Rowlight' })).toBeTruthy()
    expect(window.location.pathname).toBe('/')
    expect(performance.timeOrigin).toBe(loadedBefore)
  })

  it('connects the API client to Clerk, so a call carries the session token', async () => {
    fakeClerk.session = { getToken: () => Promise.resolve('session-token') }
    const seen: Array<string | null> = []
    worker.use(
      http.get('/api/v1/me', ({ request }) => {
        seen.push(request.headers.get('Authorization'))
        return HttpResponse.json(meAnswer)
      }),
    )
    start(putRootInPage())
    await screen.findByRole('heading', { level: 1, name: 'Rowlight' })

    await accountsReadMe()

    // The guard's own read of /me and this call: both carry the token.
    expect(seen).toEqual(['Bearer session-token', 'Bearer session-token'])
  })

  // `act` runs whatever React scheduled, so a render started before the check would be in the page afterwards.
  it('stops before it renders anything when a setting is wrong', async () => {
    vi.stubEnv('VITE_ENVIRONMENT', 'prod')
    const root = putRootInPage()

    await act(async () => {
      expect(() => start(root)).toThrow(
        'VITE_ENVIRONMENT: must be one of development, staging, production',
      )
    })

    expect(root.childElementCount).toBe(0)
  })

  it('stops, naming the setting, when the Clerk key is the secret one', async () => {
    vi.stubEnv('VITE_CLERK_PUBLISHABLE_KEY', 'sk_test_' + 'NotForTheBrowser'.repeat(2))
    const root = putRootInPage()

    await act(async () => {
      expect(() => start(root)).toThrow(
        'VITE_CLERK_PUBLISHABLE_KEY: must be a Clerk publishable key',
      )
    })

    expect(root.childElementCount).toBe(0)
    expect(fakeClerk.providerProps).toBeUndefined()
  })

  it('stops when the page has no #root element', () => {
    expect(() => start(null)).toThrow('index.html has no #root element')
  })
})
