import { ClerkOfflineError } from '@clerk/react/errors'
import { createMemoryHistory } from '@tanstack/react-router'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { AppRouter } from '@/components/app-router'
import { configureApi, connectClerk } from '@/lib/api'
import { clearFullPage, showFullPage } from '@/lib/page-state'
import { createQueryClient } from '@/lib/query-client'
import { reloadPage } from '@/lib/reload'
import { createAppRouter } from '@/router'
import { meAnswer, noShowsAnswer } from '@/test/answers'
import { fakeClerk } from '@/test/fake-clerk'
import { worker } from '@/test/worker'

vi.mock('@clerk/react', async () => (await import('@/test/fake-clerk')).fakeClerkModule)
// A real reload would end the test page.
vi.mock('@/lib/reload', () => ({ reloadPage: vi.fn<() => void>() }))

function errorBody(code: string, status: number, message = 'the text the API sent') {
  return { code, message, status, override: false, errors: [] }
}

// `GET /me` is what the guard reads first, so an error answer to it is an error of the page.
function answerMe(status: number, code: string, headers: Record<string, string> = {}) {
  worker.use(
    http.get('/api/v1/me', () => HttpResponse.json(errorBody(code, status), { status, headers })),
  )
}

function renderApp(path: string) {
  const queryClient = createQueryClient()
  // The retries of a failed read (1 s, then 2 s) have their own tests; here an error page should come at once.
  queryClient.setDefaultOptions({ queries: { retry: false } })
  const router = createAppRouter({
    queryClient,
    history: createMemoryHistory({ initialEntries: [path] }),
  })
  render(<AppRouter router={router} />)
  return router
}

// What `ApiAuth` does in the app (`components/api-auth.tsx`), made before the page renders: the guard asks for a token in
// the first moment, and the app is never routed before Clerk has loaded, which a test's instant Clerk skips.
let disconnect: (() => void) | undefined
function connectFakeClerk() {
  disconnect = connectClerk({
    getToken: (options) => fakeClerk.session?.getToken(options) ?? Promise.resolve(null),
    signOut: (redirectUrl) => fakeClerk.signOut({ redirectUrl }),
    addListener: (callback) => fakeClerk.addListener(callback),
  })
}

const heading = () => screen.findByRole('heading', { level: 1 })

beforeEach(() => {
  configureApi()
  fakeClerk.reset()
  fakeClerk.set({ isSignedIn: true })
  fakeClerk.session = { getToken: () => Promise.resolve('token') }
  vi.mocked(reloadPage).mockClear()
  connectFakeClerk()
})

afterEach(() => {
  disconnect?.()
  clearFullPage()
  vi.useRealTimers()
  vi.unstubAllEnvs()
})

describe('the page that cannot be shown', () => {
  it('says the account is suspended, keeps the footer, and never signs anyone out', async () => {
    const signOut = vi.fn<() => Promise<void>>(() => Promise.resolve())
    fakeClerk.signOut = signOut
    answerMe(403, 'ACCOUNT_SUSPENDED')
    renderApp('/')

    expect((await heading()).textContent).toBe('Your account is suspended')

    expect(
      within(screen.getByRole('contentinfo')).getByText('Demo site. No real money is charged.'),
    ).toBeTruthy()
    expect(signOut).not.toHaveBeenCalled()
    await waitFor(() => expect(document.title).toBe('Something went wrong · Nigazh'))
  })

  it('says the page is not for this account on any other 403', async () => {
    answerMe(403, 'FORBIDDEN')
    renderApp('/')

    expect((await heading()).textContent).toBe("You don't have access to this page.")
    expect(screen.getByRole('link', { name: 'Go to the home page' }).getAttribute('href')).toBe('/')
  })

  it('says the thing was not found on a 404', async () => {
    answerMe(404, 'NOT_FOUND')
    renderApp('/')

    expect((await heading()).textContent).toBe('We could not find this page')
  })

  it('offers sign-in, with the wanted page, when a 401 reaches the page', async () => {
    const signOut = vi.fn<() => Promise<void>>(() => Promise.resolve())
    fakeClerk.signOut = signOut
    answerMe(401, 'UNAUTHORIZED')
    renderApp('/?city=Pune')

    expect((await heading()).textContent).toBe('Please sign in again')

    const link = screen.getByRole('link', { name: 'Sign in' })
    expect(link.getAttribute('href')).toBe('/sign-in?redirect_url=%2F%3Fcity%3DPune')
  })

  it('says "back soon" and reloads after the seconds the API named', async () => {
    answerMe(503, 'SERVICE_UNAVAILABLE', { 'Retry-After': '1' })
    renderApp('/')

    expect((await heading()).textContent).toBe('We will be back in a few minutes')

    await vi.waitFor(() => expect(reloadPage).toHaveBeenCalledOnce(), { timeout: 3000 })
  })

  it('says sign-in is unavailable on the API code for it', async () => {
    answerMe(503, 'SIGN_IN_UNAVAILABLE')
    renderApp('/')

    expect((await heading()).textContent).toBe('Sign-in is unavailable right now')
  })

  it('says sign-in is unavailable when Clerk cannot be reached for a token', async () => {
    fakeClerk.session = { getToken: () => Promise.reject(new ClerkOfflineError('offline')) }
    renderApp('/')

    expect((await heading()).textContent).toBe('Sign-in is unavailable right now')
  })

  it('gives the plain message with the request ID of a failure on our side', async () => {
    answerMe(500, 'INTERNAL_SERVER_ERROR', { 'X-Request-ID': 'req-123' })
    renderApp('/')

    expect((await heading()).textContent).toBe('Something went wrong on our side')

    expect(screen.getByText('req-123')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Copy request ID' })).toBeTruthy()
    expect(screen.getByText('Something went wrong on our side. Please try again.')).toBeTruthy()
  })

  it('loads the page again when the person presses Try again', async () => {
    answerMe(500, 'INTERNAL_SERVER_ERROR')
    const user = userEvent.setup()
    renderApp('/')
    await heading()

    worker.use(
      http.get('/api/v1/me', () => HttpResponse.json(meAnswer)),
      http.get('/api/v1/shows', () => HttpResponse.json(noShowsAnswer)),
    )
    await user.click(screen.getByRole('button', { name: 'Try again' }))

    await waitFor(() => expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('Shows'))
  })

  it('says the person seems to be offline when the request got no answer', async () => {
    worker.use(http.get('/api/v1/me', () => HttpResponse.error()))
    renderApp('/')

    expect((await heading()).textContent).toBe('You seem to be offline')
    expect(
      screen.getByText('We could not reach the server. Check your connection and try again.'),
    ).toBeTruthy()
  })

  it('shows the text of a 503 that a page would show in place, when it reaches here', async () => {
    answerMe(503, 'BOOKING_PAUSED')
    renderApp('/')

    expect((await heading()).textContent).toBe('Something went wrong on our side')
    expect(
      screen.getByText('Booking is paused for a moment. You can still browse shows.'),
    ).toBeTruthy()
  })

  it('shows a stack trace in development', async () => {
    answerMe(500, 'INTERNAL_SERVER_ERROR')
    renderApp('/')
    await heading()

    expect(document.querySelector('pre')?.textContent).toContain('ApiError')
  })
})

describe('the page of a production build', () => {
  it('shows no stack trace', async () => {
    // Vite sets `import.meta.env.DEV` to false in a production build.
    vi.stubEnv('DEV', false)
    answerMe(500, 'INTERNAL_SERVER_ERROR')
    renderApp('/')

    await heading()

    expect(document.querySelector('pre')).toBeNull()
  })
})

describe('an address that is no page', () => {
  it.each([
    ['signed in', true],
    ['signed out', false],
  ])('shows the 404 page and its title when %s', async (_name, isSignedIn) => {
    fakeClerk.set({ isSignedIn })
    worker.use(http.get('/api/v1/me', () => HttpResponse.json(meAnswer)))
    renderApp('/no/such/page')

    expect((await heading()).textContent).toBe('We could not find this page')

    expect(screen.getByRole('link', { name: 'Go to the home page' }).getAttribute('href')).toBe('/')
    await waitFor(() => expect(document.title).toBe('Page not found · Nigazh'))
  })
})

describe('a failure from a change, shown in place of whatever page it was', () => {
  it('replaces the page, keeps the footer, and ends when the person goes to another page', async () => {
    worker.use(
      http.get('/api/v1/me', () => HttpResponse.json(meAnswer)),
      http.get('/api/v1/shows', () => HttpResponse.json(noShowsAnswer)),
    )
    const router = renderApp('/')
    await waitFor(() => expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('Shows'))

    act(() => showFullPage({ kind: 'backSoon', retryAfter: 30 }))

    expect((await heading()).textContent).toBe('We will be back in a few minutes')
    expect(screen.getByText('Demo site. No real money is charged.')).toBeTruthy()
    await act(() => router.navigate({ to: '/sign-in/$', params: { _splat: '' } }))
    expect(await screen.findByText('The Clerk sign-in form')).toBeTruthy()
    expect(screen.queryByText('We will be back in a few minutes')).toBeNull()
  })
})

describe('Clerk that cannot load', () => {
  it('says sign-in is unavailable, keeps the header and footer, and reloads after 30 seconds', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    fakeClerk.set({ isLoaded: false, status: 'error' })
    const queryClient = createQueryClient()
    const router = createAppRouter({ queryClient })

    render(<AppRouter router={router} />)

    expect(screen.getByRole('heading', { level: 1 }).textContent).toBe(
      'Sign-in is unavailable right now',
    )
    expect(screen.getByRole('link', { name: 'Nigazh' }).getAttribute('href')).toBe('/')
    expect(screen.getByText('Demo site. No real money is charged.')).toBeTruthy()
    act(() => {
      vi.advanceTimersByTime(29_999)
    })
    expect(reloadPage).not.toHaveBeenCalled()
    act(() => {
      vi.advanceTimersByTime(1)
    })
    expect(reloadPage).toHaveBeenCalledOnce()
  })

  // A guarded page waits in its guard; the router shows its loading screen after 200 ms (V1.1 15).
  it('shows only the loading screen while Clerk is still loading', async () => {
    fakeClerk.set({ isLoaded: false, status: 'loading' })
    const router = createAppRouter({ queryClient: createQueryClient() })

    render(<AppRouter router={router} />)

    expect(await screen.findByRole('status', { name: 'Loading' })).toBeTruthy()
    expect(screen.queryByRole('heading', { level: 1 })).toBeNull()
  })
})
