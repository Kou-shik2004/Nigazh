import * as Sentry from '@sentry/react'
import { act, screen } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { client } from '@/client/client.gen'
import { accountsReadMe } from '@/client/sdk.gen'
import { queryClient } from '@/lib/query-client'
import { reloadPage } from '@/lib/reload'
import { start } from '@/start'
import { meAnswer, noShowsAnswer } from '@/test/answers'
import { fakeClerk } from '@/test/fake-clerk'
import { worker } from '@/test/worker'

vi.mock('@clerk/react', async () => (await import('@/test/fake-clerk')).fakeClerkModule)
// A real reload would end the test page.
vi.mock('@/lib/reload', () => ({ reloadPage: vi.fn<() => void>() }))

const publishableKey = 'pk_test_example-not-a-real-key'

function putRootInPage(path = '/') {
  // The app reads the browser's address; the test page's own address is not a route of the app.
  window.history.replaceState(null, '', path)
  const root = document.createElement('div')
  document.body.replaceChildren(root)
  return root
}

// The app each test started, stopped after it: a running app would keep its listeners and its Clerk link into the next test.
let stop: (() => void) | undefined
function run(container: HTMLElement) {
  stop = start(container)
}

describe('start', () => {
  beforeEach(() => {
    fakeClerk.reset()
    fakeClerk.set({ isSignedIn: true })
    queryClient.clear()
    worker.use(
      http.get('/api/v1/me', () => HttpResponse.json(meAnswer)),
      http.get('/api/v1/shows', () => HttpResponse.json(noShowsAnswer)),
    )
    vi.stubEnv('VITE_ENVIRONMENT', 'development')
    vi.stubEnv('VITE_CLERK_PUBLISHABLE_KEY', publishableKey)
    vi.stubEnv('VITE_TURNSTILE_SITE_KEY', '1x00000000000000000000AA')
    vi.stubEnv('VITE_SITE_URL', 'https://nigazh.example')
  })
  afterEach(async () => {
    act(() => stop?.())
    stop = undefined
    vi.unstubAllEnvs()
    document.body.replaceChildren()
    await Sentry.close()
  })

  it('renders the app when the settings are valid', async () => {
    run(putRootInPage())

    expect((await screen.findByRole('heading', { level: 1, name: 'Shows' })).textContent).toBe(
      'Shows',
    )
  })

  // The config is changed first, so the check cannot pass on what an earlier test left in the shared client.
  it('configures the API client before the first page asks it for anything', async () => {
    client.setConfig({ baseUrl: 'https://elsewhere.example', throwOnError: false })

    run(putRootInPage())

    await screen.findByRole('heading', { level: 1, name: 'Shows' })
    expect(client.getConfig()).toMatchObject({ baseUrl: '', throwOnError: true })
  })

  it('gives Clerk the publishable key of the settings', async () => {
    run(putRootInPage())

    await screen.findByRole('heading', { level: 1, name: 'Shows' })
    expect(fakeClerk.providerProps?.publishableKey).toBe(publishableKey)
  })

  // Clerk's own sign-out buttons (the account page, later) end on the sign-in page, as the 401 path does.
  it('sends a person who signs out through Clerk to the sign-in page', async () => {
    run(putRootInPage())

    await screen.findByRole('heading', { level: 1, name: 'Shows' })
    expect(fakeClerk.providerProps?.afterSignOutUrl).toBe('/sign-in')
  })

  // Clerk moves between its own steps, and to the page after sign-in, by calling these. Through the router, the page is
  // not loaded again and the query cache stays.
  it('lets Clerk move through the router, without loading the page again', async () => {
    run(putRootInPage())
    await screen.findByRole('heading', { level: 1, name: 'Shows' })
    const loadedBefore = performance.timeOrigin
    const { routerPush, routerReplace } = fakeClerk.providerProps as {
      routerPush: (to: string) => void
      routerReplace: (to: string) => void
    }

    act(() => routerPush('/sign-in/factor-one'))
    expect(await screen.findByText('The Clerk sign-in form')).toBeTruthy()
    expect(window.location.pathname).toBe('/sign-in/factor-one')

    act(() => routerReplace('/'))
    expect(await screen.findByRole('heading', { level: 1, name: 'Shows' })).toBeTruthy()
    // Clerk went to `/`, which is the index page and leads to the Show list.
    expect(window.location.pathname).toBe('/shows')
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
    // As the real Clerk does, it loads after the first render (its script comes from its own host), and the guard's read
    // of /me waits for it. A Clerk loaded on the first render would let the router's guard, which starts in a layout
    // effect, ask before `ApiAuth`'s effect has made the link: a case the real Clerk never makes.
    fakeClerk.set({ isLoaded: false })
    act(() => run(putRootInPage()))
    act(() => fakeClerk.set({ isLoaded: true, isSignedIn: true }))
    await screen.findByRole('heading', { level: 1, name: 'Shows' })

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

  describe('crash reports', () => {
    const release = '0123456789abcdef0123456789abcdef01234567'

    it('starts Sentry with the release in a production build', async () => {
      vi.stubEnv('VITE_ENVIRONMENT', 'production')
      vi.stubEnv('VITE_SENTRY_DSN', 'https://publicexample@sentry.invalid/1')
      vi.stubEnv('VITE_RELEASE', release)
      run(putRootInPage())

      await screen.findByRole('heading', { level: 1, name: 'Shows' })

      expect(Sentry.getClient()?.getOptions()).toMatchObject({ release, environment: 'production' })
    })

    // The hooks of `createRoot` are what report a page that crashed. The page is made to fail by a /me that answers 500, and
    // the report is read where it leaves the browser: at the address in the DSN.
    it('reports a page that crashes, through the hooks it gives React', async () => {
      vi.stubEnv('VITE_ENVIRONMENT', 'production')
      vi.stubEnv('VITE_SENTRY_DSN', 'https://publicexample@sentry.invalid/1')
      vi.stubEnv('VITE_RELEASE', release)
      const reports: string[] = []
      worker.use(
        http.post('https://sentry.invalid/api/1/envelope/', async ({ request }) => {
          reports.push(await request.text())
          return HttpResponse.json({})
        }),
        http.get('/api/v1/me', () =>
          HttpResponse.json(
            {
              code: 'INTERNAL_SERVER_ERROR',
              message: 'a crash for the report',
              status: 500,
              override: false,
              errors: [],
            },
            { status: 500 },
          ),
        ),
      )
      // The app's reads are tried three times, 1 s and 2 s apart; this test is about the report, not the retries.
      const before = queryClient.getDefaultOptions()
      queryClient.setDefaultOptions({ queries: { ...before.queries, retry: false } })
      run(putRootInPage())

      await vi.waitFor(
        () => expect(reports.some((body) => body.includes('a crash for the report'))).toBe(true),
        {
          timeout: 8000,
        },
      )

      expect(reports.filter((body) => body.includes('a crash for the report'))).toHaveLength(1)
      expect(reports.join('')).toContain(release)
      queryClient.setDefaultOptions(before)
    })

    it.each(['development', 'staging'])('does not start Sentry in %s', async (environment) => {
      vi.stubEnv('VITE_ENVIRONMENT', environment)
      run(putRootInPage())

      await screen.findByRole('heading', { level: 1, name: 'Shows' })

      expect(Sentry.getClient()).toBeUndefined()
    })
  })

  describe('a stale chunk after a deploy', () => {
    function preloadError() {
      const event = new Event('vite:preloadError', { cancelable: true })
      window.dispatchEvent(event)
      return event
    }

    beforeEach(() => {
      sessionStorage.clear()
      vi.mocked(reloadPage).mockClear()
    })

    it('reloads once while the router is going to another page', async () => {
      run(putRootInPage('/sign-in'))
      await screen.findByText('The Clerk sign-in form')
      // The guard waits for /me, so the router stays "loading" until the test lets the answer through.
      let openGate: () => void = () => undefined
      const gate = new Promise<void>((resolve) => {
        openGate = resolve
      })
      let asked = false
      worker.use(
        http.get('/api/v1/me', async () => {
          asked = true
          await gate
          return HttpResponse.json(meAnswer)
        }),
      )
      const { routerPush } = fakeClerk.providerProps as { routerPush: (to: string) => void }
      act(() => routerPush('/'))
      await vi.waitFor(() => expect(asked).toBe(true))

      const event = preloadError()

      expect(reloadPage).toHaveBeenCalledOnce()
      expect(event.defaultPrevented).toBe(true)
      openGate()
    })

    it('does nothing while the router is idle (a hover on a link)', async () => {
      run(putRootInPage())
      await screen.findByRole('heading', { level: 1, name: 'Shows' })

      const event = preloadError()

      expect(reloadPage).not.toHaveBeenCalled()
      expect(event.defaultPrevented).toBe(false)
    })
  })
})
