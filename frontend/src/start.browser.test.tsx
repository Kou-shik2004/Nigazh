import { act, screen } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { client } from '@/client/client.gen'
import { accountsReadMe } from '@/client/sdk.gen'
import { start } from '@/start'
import { worker } from '@/test/worker'

const publishableKey = 'pk_test_example-not-a-real-key'

// Clerk's own script cannot be loaded in a test, so its SDK is replaced at the edge: a provider that shows its children
// and keeps the props it got, and a `useClerk` that gives back a signed-in session.
const clerk = vi.hoisted(() => ({
  providerProps: undefined as { publishableKey?: string; afterSignOutUrl?: string } | undefined,
  instance: {
    session: { getToken: () => Promise.resolve('session-token') },
    signOut: () => Promise.resolve(),
    addListener: () => () => undefined,
  },
}))

vi.mock('@clerk/react', () => ({
  ClerkProvider: (props: {
    children: React.ReactNode
    publishableKey?: string
    afterSignOutUrl?: string
  }) => {
    clerk.providerProps = {
      publishableKey: props.publishableKey,
      afterSignOutUrl: props.afterSignOutUrl,
    }
    return props.children
  },
  useClerk: () => clerk.instance,
}))

function putRootInPage() {
  // The app reads the browser's address; the test page's own address is not a route of the app.
  window.history.replaceState(null, '', '/')
  const root = document.createElement('div')
  document.body.replaceChildren(root)
  return root
}

describe('start', () => {
  beforeEach(() => {
    clerk.providerProps = undefined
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
    expect(clerk.providerProps?.publishableKey).toBe(publishableKey)
  })

  // Clerk's own sign-out buttons (the account page, later) end on the sign-in page, as the 401 path does.
  it('sends a person who signs out through Clerk to the sign-in page', async () => {
    start(putRootInPage())

    await screen.findByRole('heading', { level: 1, name: 'Rowlight' })
    expect(clerk.providerProps?.afterSignOutUrl).toBe('/sign-in')
  })

  it('connects the API client to Clerk, so a call carries the session token', async () => {
    const seen: Array<string | null> = []
    worker.use(
      http.get('/api/v1/me', ({ request }) => {
        seen.push(request.headers.get('Authorization'))
        return HttpResponse.json({})
      }),
    )
    start(putRootInPage())
    await screen.findByRole('heading', { level: 1, name: 'Rowlight' })

    await accountsReadMe()

    expect(seen).toEqual(['Bearer session-token'])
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
    expect(clerk.providerProps).toBeUndefined()
  })

  it('stops when the page has no #root element', () => {
    expect(() => start(null)).toThrow('index.html has no #root element')
  })
})
