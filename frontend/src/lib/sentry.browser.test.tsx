import { ClerkOfflineError } from '@clerk/react/errors'
import * as Sentry from '@sentry/react'
import { createMemoryHistory } from '@tanstack/react-router'
import { http, HttpResponse } from 'msw'
import { createRoot } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { AppRouter } from '@/components/app-router'
import type { Env } from '@/env'
import { configureApi } from '@/lib/api'
import { createQueryClient } from '@/lib/query-client'
import { startSentry } from '@/lib/sentry'
import { createAppRouter } from '@/router'
import { apiError } from '@/test/api-error'
import { fakeClerk } from '@/test/fake-clerk'
import { worker } from '@/test/worker'

vi.mock('@clerk/react', async () => (await import('@/test/fake-clerk')).fakeClerkModule)

const release = '0123456789abcdef0123456789abcdef01234567'
const production: Env = {
  VITE_ENVIRONMENT: 'production',
  VITE_CLERK_PUBLISHABLE_KEY: 'pk_test_example-not-a-real-key',
  VITE_TURNSTILE_SITE_KEY: '1x00000000000000000000AA',
  VITE_SITE_URL: 'https://rowlight.example',
  VITE_SENTRY_DSN: 'https://publicexample@sentry.invalid/1',
  VITE_RELEASE: release,
}

// What the SDK sent, read from a transport of our own: the real SDK, with nothing leaving the page.
type SentEvent = {
  release?: string
  environment?: string
  exception?: { values?: { value?: string }[] }
}
const sent: SentEvent[] = []

const transport: NonNullable<Parameters<typeof Sentry.init>[0]>['transport'] = () => ({
  send: (envelope) => {
    for (const [header, payload] of envelope[1]) {
      if (header.type === 'event') sent.push(payload as SentEvent)
    }
    return Promise.resolve({})
  },
  flush: () => Promise.resolve(true),
})

// Events about the crash under test. The page runs inside the test runner, which has its own errors.
async function sentAbout(message: string) {
  await Sentry.flush(2000)
  return sent.filter((event) => event.exception?.values?.some((value) => value.value === message))
}

beforeEach(() => {
  sent.length = 0
})

afterEach(async () => {
  await Sentry.close()
})

describe('startSentry', () => {
  it('sends a bug of ours with the release and the environment', async () => {
    startSentry(production, transport)

    Sentry.captureException(new Error('a bug of ours'))

    const events = await sentAbout('a bug of ours')
    expect(events).toHaveLength(1)
    expect(events[0]).toMatchObject({ release, environment: 'production' })
  })

  it('sends an API answer of 500, the first status that is ours to fix', async () => {
    startSentry(production, transport)

    Sentry.captureException(
      apiError({ status: 500, code: 'INTERNAL_SERVER_ERROR', message: 'a 500' }),
    )

    expect(await sentAbout('a 500')).toHaveLength(1)
  })

  // Each of these is a message of the design's E8 that is counted in Faro instead.
  it.each([
    ['a 404', apiError({ status: 404, code: 'NOT_FOUND', message: 'dropped 404' })],
    ['a 499', apiError({ status: 499, code: 'ANYTHING', message: 'dropped 499' })],
    ['an expected 503', apiError({ status: 503, code: 'BOOKING_PAUSED', message: 'dropped 503' })],
    ['Clerk not reachable', new ClerkOfflineError('dropped offline Clerk')],
    ['a dropped connection', new TypeError('Failed to fetch')],
  ])('drops %s', async (_name, error) => {
    startSentry(production, transport)

    Sentry.captureException(error)
    // A bug sent after it is the proof that the SDK was running and the first one was dropped, not just late.
    Sentry.captureException(new Error('the bug after'))

    await sentAbout('the bug after')
    expect(sent.map((event) => event.exception?.values?.[0]?.value)).toEqual(['the bug after'])
  })

  it.each(['development', 'staging'] as const)('is off in %s', async (environment) => {
    const hooks = startSentry({ ...production, VITE_ENVIRONMENT: environment }, transport)

    Sentry.captureException(new Error('not sent'))

    expect(await sentAbout('not sent')).toHaveLength(0)
    expect(Sentry.getClient()).toBeUndefined()
    expect(hooks).toEqual({})
  })

  it('does no tracing in the browser', () => {
    startSentry(production, transport)

    const options = Sentry.getClient()?.getOptions()
    expect(options?.tracesSampleRate).toBeUndefined()
    expect(options?.integrations.map((integration) => integration.name)).not.toContain(
      'BrowserTracing',
    )
  })

  it('hands React the three hooks that report what the boundaries and the root catch', () => {
    const hooks = startSentry(production, transport)

    expect(Object.keys(hooks).sort()).toEqual([
      'onCaughtError',
      'onRecoverableError',
      'onUncaughtError',
    ])
  })
})

describe('a crash in the page', () => {
  // Outside React's `act`: inside it, React hands an uncaught error back to the test instead of to the root's hook,
  // and the hook is what this tests.
  beforeEach(() => {
    Reflect.set(globalThis, 'IS_REACT_ACT_ENVIRONMENT', false)
  })
  afterEach(() => {
    Reflect.set(globalThis, 'IS_REACT_ACT_ENVIRONMENT', true)
  })

  function mount(ui: React.ReactNode) {
    const container = document.createElement('div')
    document.body.append(container)
    const root = createRoot(container, startSentry(production, transport))
    root.render(ui)
    return () => {
      root.unmount()
      container.remove()
    }
  }

  it('that nothing catches reaches Sentry once', async () => {
    function Crash(): never {
      throw new Error('a render crash')
    }
    const unmount = mount(<Crash />)

    await expect.poll(() => sentAbout('a render crash').then((events) => events.length)).toBe(1)

    unmount()
  })

  describe('that the router catches', () => {
    beforeEach(() => {
      configureApi()
      fakeClerk.reset()
      fakeClerk.set({ isSignedIn: true })
      fakeClerk.session = { getToken: () => Promise.resolve('token') }
    })

    function mountApp() {
      const router = createAppRouter({
        queryClient: createQueryClient(),
        history: createMemoryHistory({ initialEntries: ['/'] }),
      })
      return mount(<AppRouter router={router} />)
    }

    it('reaches Sentry once', async () => {
      worker.use(
        http.get('/api/v1/me', () =>
          HttpResponse.json(
            {
              code: 'INTERNAL_SERVER_ERROR',
              message: 'a failed /me',
              status: 500,
              override: false,
              errors: [],
            },
            { status: 500 },
          ),
        ),
      )
      const unmount = mountApp()

      // The app's own query client tries a failed read twice more, after 1 s and after 2 s (E3), so the page fails
      // about 3 s in.
      await expect
        .poll(() => sentAbout('a failed /me').then((events) => events.length), { timeout: 8000 })
        .toBe(1)

      await Sentry.flush(2000)
      expect(await sentAbout('a failed /me')).toHaveLength(1)
      unmount()
    })

    it('stays out of Sentry when it is an answer the API meant to send', async () => {
      worker.use(
        http.get('/api/v1/me', () =>
          HttpResponse.json(
            {
              code: 'FORBIDDEN',
              message: 'a refused /me',
              status: 403,
              override: false,
              errors: [],
            },
            { status: 403 },
          ),
        ),
      )
      const unmount = mountApp()
      // Another bug, sent after: when it has arrived, the 403 would have too.
      await vi.waitFor(() =>
        expect(document.body.textContent).toContain("You don't have access to this page."),
      )
      Sentry.captureException(new Error('the bug after the 403'))

      await sentAbout('the bug after the 403')
      expect(sent.map((event) => event.exception?.values?.[0]?.value)).not.toContain(
        'a refused /me',
      )
      unmount()
    })
  })
})
