import { createMemoryHistory } from '@tanstack/react-router'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AppRouter } from '@/components/app-router'
import { configureApi } from '@/lib/api'
import { createQueryClient } from '@/lib/query-client'
import { createAppRouter } from '@/router'
import { meAnswer, noShowsAnswer } from '@/test/answers'
import { fakeClerk } from '@/test/fake-clerk'
import { worker } from '@/test/worker'

vi.mock('@clerk/react', async () => (await import('@/test/fake-clerk')).fakeClerkModule)

function answerMe() {
  const calls: string[] = []
  worker.use(
    http.get('/api/v1/me', ({ request }) => {
      calls.push(request.url)
      return HttpResponse.json(meAnswer)
    }),
    http.get('/api/v1/shows', () => HttpResponse.json(noShowsAnswer)),
  )
  return calls
}

function renderApp(path: string) {
  const queryClient = createQueryClient()
  const router = createAppRouter({
    queryClient,
    history: createMemoryHistory({ initialEntries: [path] }),
  })
  render(<AppRouter router={router} />)
  return { router, queryClient }
}

const where = (router: ReturnType<typeof renderApp>['router']) => router.state.location.href

// The API client as `start()` leaves it: its interceptors turn an error answer into an `ApiError`.
beforeEach(() => {
  configureApi()
  fakeClerk.reset()
})

describe('a signed-out visit to a guarded page', () => {
  it('lands on sign-in with the wanted page in the address, and reads no data', async () => {
    const calls = answerMe()
    const { router } = renderApp('/')

    expect(await screen.findByText('The Clerk sign-in form')).toBeTruthy()

    expect(where(router)).toBe('/sign-in?redirect_url=%2F')
    expect(calls).toEqual([])
  })

  it('keeps the whole wanted page, query and all, in the address', async () => {
    const { router } = renderApp('/?page=2&city=Pune')

    await screen.findByText('The Clerk sign-in form')

    expect(where(router)).toBe('/sign-in?redirect_url=%2F%3Fpage%3D2%26city%3DPune')
  })
})

describe('the sign-in page', () => {
  it('is public, shows Clerk with path routing, and sends the person back to the wanted page', async () => {
    fakeClerk.set({ isSignedIn: false })
    renderApp('/sign-in?redirect_url=%2Fshows%3Fcity%3DPune')

    await screen.findByText('The Clerk sign-in form')

    expect(fakeClerk.signInProps).toMatchObject({
      routing: 'path',
      path: '/sign-in',
      forceRedirectUrl: '/shows?city=Pune',
    })
  })

  it('sends the person to the home page when nothing is wanted', async () => {
    renderApp('/sign-in')

    await screen.findByText('The Clerk sign-in form')

    expect(fakeClerk.signInProps).toMatchObject({ forceRedirectUrl: '/' })
  })

  // D16 and the address bar: anyone can write this, so a value that is not a path of this site is not used.
  it.each([
    ['a protocol-relative URL', '//evil.com'],
    ['an https URL', 'https://evil.com'],
    ['a backslash', '/\\evil.com'],
    ['a javascript URL', 'javascript:alert(1)'],
  ])('does not send the person to %s', async (_name, wanted) => {
    renderApp(`/sign-in?redirect_url=${encodeURIComponent(wanted)}`)

    await screen.findByText('The Clerk sign-in form')

    expect(fakeClerk.signInProps).toMatchObject({ forceRedirectUrl: '/' })
  })

  it('handles the steps Clerk adds below it (the splat route)', async () => {
    renderApp('/sign-in/factor-one')

    expect(await screen.findByText('The Clerk sign-in form')).toBeTruthy()
  })
})

describe('a signed-in visit to a guarded page', () => {
  beforeEach(() => fakeClerk.set({ isSignedIn: true }))

  it('shows the page and reads /me once, however often the person comes back to it', async () => {
    const calls = answerMe()
    const { router } = renderApp('/shows')
    await screen.findByRole('heading', { level: 1, name: 'Shows' })

    await act(() => router.navigate({ to: '/sign-in/$', params: { _splat: '' } }))
    await act(() => router.navigate({ to: '/shows' }))
    await screen.findByRole('heading', { level: 1, name: 'Shows' })

    expect(calls).toHaveLength(1)
  })

  it('reads /me again after the cache is emptied by a sign-out', async () => {
    const calls = answerMe()
    const { router, queryClient } = renderApp('/shows')
    await screen.findByRole('heading', { level: 1, name: 'Shows' })

    queryClient.clear()
    await act(() => router.navigate({ to: '/sign-in/$', params: { _splat: '' } }))
    await act(() => router.navigate({ to: '/shows' }))
    await screen.findByRole('heading', { level: 1, name: 'Shows' })

    expect(calls).toHaveLength(2)
  })

  // 403 is "signed in, not allowed" (design 3): never a sign-out, never the sign-in page. The page for it is 04-08's.
  it('does not send a suspended account to sign-in', async () => {
    worker.use(
      http.get('/api/v1/me', () =>
        HttpResponse.json(
          {
            code: 'ACCOUNT_SUSPENDED',
            message: 'This account is suspended',
            status: 403,
            override: false,
            errors: [],
          },
          { status: 403 },
        ),
      ),
    )
    const { router } = renderApp('/shows')

    // The router keeps its status "pending" for about a second after a failed load (its pending minimum).
    await waitFor(() => expect(router.state.status).toBe('idle'), { timeout: 4000 })

    expect(where(router)).toBe('/shows')
    expect(screen.queryByText('The Clerk sign-in form')).toBeNull()
    expect(screen.queryByRole('heading', { level: 1, name: 'Shows' })).toBeNull()
  })
})

describe('while Clerk loads', () => {
  it('shows a loading screen and neither the sign-in page nor the guarded page, then the page', async () => {
    const calls = answerMe()
    fakeClerk.set({ isLoaded: false, isSignedIn: false })
    const { router } = renderApp('/shows')

    expect(await screen.findByRole('status', { name: 'Loading' })).toBeTruthy()
    expect(screen.queryByText('The Clerk sign-in form')).toBeNull()
    expect(screen.queryByRole('heading', { level: 1, name: 'Shows' })).toBeNull()
    expect(calls).toEqual([])

    act(() => fakeClerk.set({ isLoaded: true, isSignedIn: true }))

    expect(await screen.findByRole('heading', { level: 1, name: 'Shows' })).toBeTruthy()
    expect(where(router)).toBe('/shows')
  })

  // The signed-out page must not flash for a signed-in person: nothing is routed until Clerk has answered.
  it('goes to sign-in, and never shows the guarded page, when Clerk loads signed out', async () => {
    answerMe()
    fakeClerk.set({ isLoaded: false, isSignedIn: false })
    const { router } = renderApp('/shows')
    await screen.findByRole('status', { name: 'Loading' })

    act(() => fakeClerk.set({ isLoaded: true, isSignedIn: false }))

    expect(await screen.findByText('The Clerk sign-in form')).toBeTruthy()
    expect(screen.queryByRole('heading', { level: 1, name: 'Shows' })).toBeNull()
    expect(where(router)).toBe('/sign-in?redirect_url=%2Fshows')
  })
})

// V1.1 15: a public page does not wait for Clerk; the header shows no account links until Clerk has answered.
describe('a public page while Clerk loads', () => {
  it('shows the sign-in page at once, with neither header action, then the signed-out one', async () => {
    const calls = answerMe()
    fakeClerk.set({ isLoaded: false, isSignedIn: false })
    const { router } = renderApp('/sign-in')

    expect(
      await screen.findByRole('heading', { level: 1, name: 'Your next night out starts here.' }),
    ).toBeTruthy()
    expect(screen.queryByRole('link', { name: 'Sell tickets' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Sign out' })).toBeNull()
    expect(screen.queryByRole('status', { name: 'Loading' })).toBeNull()

    act(() => fakeClerk.set({ isLoaded: true, isSignedIn: false }))

    expect(await screen.findByRole('link', { name: 'Sell tickets' })).toBeTruthy()
    expect(where(router)).toBe('/sign-in')
    expect(calls).toEqual([])
  })
})

describe('a sign-out in another tab', () => {
  it('takes this tab from a guarded page to sign-in', async () => {
    answerMe()
    fakeClerk.set({ isSignedIn: true })
    const { router } = renderApp('/shows')
    await screen.findByRole('heading', { level: 1, name: 'Shows' })

    act(() => fakeClerk.set({ isSignedIn: false }))

    expect(await screen.findByText('The Clerk sign-in form')).toBeTruthy()
    expect(where(router)).toBe('/sign-in?redirect_url=%2Fshows')
  })
})

// Frontend design 8, E11: every route sets `<Page> · <App name>`, in its loading and error states too.
describe('the tab title', () => {
  it('is the page name and the app name on the sign-in page', async () => {
    renderApp('/sign-in')
    await screen.findByText('The Clerk sign-in form')

    await waitFor(() => expect(document.title).toBe('Sign in · Nigazh'))
  })

  it('is the page name and the app name on a guarded page', async () => {
    answerMe()
    fakeClerk.set({ isSignedIn: true })
    renderApp('/shows')
    await screen.findByRole('heading', { level: 1, name: 'Shows' })

    await waitFor(() => expect(document.title).toBe('Shows · Nigazh'))
  })
})

// A failed guard goes to the root's error screen (an error in `beforeLoad` goes to the parent route's boundary), which
// replaces the whole layout: it brings its own title and keeps the frame, so help is in the same place (WCAG 3.2.6).
describe('the screen of a failed guard', () => {
  async function renderFailedGuard() {
    worker.use(
      http.get('/api/v1/me', () =>
        HttpResponse.json(
          {
            code: 'INTERNAL_SERVER_ERROR',
            message: 'Something went wrong on our side. Please try again.',
            status: 500,
            override: false,
            errors: [],
          },
          { status: 500 },
        ),
      ),
    )
    fakeClerk.set({ isSignedIn: true })
    const { router } = renderApp('/')
    await waitFor(() => expect(router.state.status).toBe('idle'), { timeout: 8000 })
  }

  it('has the title of the error and the app name', async () => {
    await renderFailedGuard()

    await waitFor(() => expect(document.title).toBe('Something went wrong · Nigazh'))
  }, 15_000)

  it('says what went wrong in our words and keeps the header and the footer', async () => {
    await renderFailedGuard()

    // 04-08 replaced the bare message with the real error page: the alert now holds a heading, this same message and the
    // Try again button. The message itself is unchanged.
    const alert = await screen.findByRole('alert')
    expect(within(alert).getByRole('heading', { level: 1 }).textContent).toBe(
      'Something went wrong on our side',
    )
    expect(
      within(alert).getByText('Something went wrong on our side. Please try again.'),
    ).toBeTruthy()
    expect(screen.getByRole('banner')).toBeTruthy()
    expect(screen.getByRole('contentinfo')).toBeTruthy()
  }, 15_000)
})
