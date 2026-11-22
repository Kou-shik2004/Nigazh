import { createMemoryHistory } from '@tanstack/react-router'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { AppRouter } from '@/components/app-router'
import { configureApi } from '@/lib/api'
import { createQueryClient } from '@/lib/query-client'
import { createAppRouter } from '@/router'
import { meAnswer, noShowsAnswer, showsAnswer } from '@/test/answers'
import { fakeClerk } from '@/test/fake-clerk'
import { must } from '@/test/helpers'
import { worker } from '@/test/worker'

vi.mock('@clerk/react', async () => (await import('@/test/fake-clerk')).fakeClerkModule)

function answer(shows: typeof showsAnswer | typeof noShowsAnswer = showsAnswer) {
  const calls: string[] = []
  worker.use(
    http.get('/api/v1/me', () => HttpResponse.json(meAnswer)),
    http.get('/api/v1/shows', ({ request }) => {
      calls.push(request.url)
      return HttpResponse.json(shows)
    }),
  )
  return calls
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

beforeEach(() => {
  configureApi()
  fakeClerk.reset()
  fakeClerk.set({ isSignedIn: true })
})

describe('the index page', () => {
  it('goes to the Show list', async () => {
    answer()
    const router = renderApp('/')

    expect(await screen.findByRole('heading', { level: 1, name: 'Shows' })).toBeTruthy()

    expect(router.state.location.pathname).toBe('/shows')
  })

  // The guard runs first: a signed-out visit to `/` ends at sign-in with the Show list as the wanted page.
  it('sends a signed-out visitor to sign-in, wanting the Show list', async () => {
    fakeClerk.set({ isSignedIn: false })
    const calls = answer()
    const router = renderApp('/')

    await screen.findByText('The Clerk sign-in form')

    expect(router.state.location.href).toBe('/sign-in?redirect=%2F')
    expect(calls).toEqual([])
  })
})

describe('the Show list', () => {
  it('shows each Show with its performer, its Venue and its date in India time', async () => {
    answer()
    renderApp('/shows')
    await screen.findByRole('heading', { level: 1, name: 'Shows' })

    const items = await screen.findAllByRole('listitem')

    expect(items).toHaveLength(2)
    const [first, second] = [must(items[0]), must(items[1])]

    expect(within(first).getByRole('heading', { level: 2 }).textContent).toBe('Midnight Ragas')
    expect(first.textContent).toContain('Arijit Singh')
    expect(first.textContent).toContain('Jio World Garden, Mumbai')
    // 20:30 UTC on 5 Dec is 2:00 am on 6 Dec in India.
    expect(within(first).getByText('6 Dec 2026, 2:00 am')).toBeTruthy()
    expect(within(second).getByRole('heading', { level: 2 }).textContent).toBe('Monsoon Sessions')
    expect(within(second).getByText('20 Dec 2026, 7:00 pm')).toBeTruthy()
  })

  it('sets the tab title', async () => {
    answer()
    renderApp('/shows')

    await screen.findAllByRole('listitem')

    expect(document.title).toBe('Shows · Rowlight')
  })

  // Design 3: the list is kept a minute. Only `Date` is moved, so the router and the mock server keep running. The
  // margin of a second on each side is the time the test itself takes between the first read and the visit back.
  describe('coming back to the list', () => {
    afterEach(() => vi.useRealTimers())

    async function visitBackAfter(milliseconds: number) {
      const calls = answer()
      const router = renderApp('/shows')
      await screen.findAllByRole('listitem')
      vi.useFakeTimers({ toFake: ['Date'], now: Date.now() })
      vi.setSystemTime(Date.now() + milliseconds)

      await act(() => router.navigate({ to: '/privacy' }))
      await screen.findByRole('heading', { level: 1, name: 'Privacy notice' })
      await act(() => router.navigate({ to: '/shows' }))
      await screen.findAllByRole('listitem')
      // A list that is stale is read again as the page mounts, a moment after it shows.
      await new Promise((settle) => setTimeout(settle, 300))
      return calls
    }

    it('reads nothing again just under a minute later', async () => {
      expect(await visitBackAfter(59_000)).toHaveLength(1)
    })

    it('reads the list again just over a minute later', async () => {
      expect(await visitBackAfter(61_000)).toHaveLength(2)
    })
  })

  it('says so when there are no Shows', async () => {
    answer(noShowsAnswer)
    renderApp('/shows')

    expect(
      await screen.findByRole('heading', { level: 2, name: 'No Shows right now' }),
    ).toBeTruthy()

    expect(screen.queryByRole('list')).toBeNull()
    expect(screen.getByText('New Shows appear here as Organizers add them.')).toBeTruthy()
  })

  // The router waits a second before it shows a pending screen (its default), then keeps it for half a second.
  it('shows a skeleton, marked busy, while the list is on its way', async () => {
    let release: () => void = () => undefined
    const held = new Promise<void>((resolve) => (release = resolve))
    worker.use(
      http.get('/api/v1/me', () => HttpResponse.json(meAnswer)),
      http.get('/api/v1/shows', async () => {
        await held
        return HttpResponse.json(showsAnswer)
      }),
    )
    renderApp('/shows')

    const region = await screen.findByRole(
      'region',
      { name: 'Shows', busy: true },
      { timeout: 3000 },
    )
    expect(region.querySelectorAll('[data-slot="skeleton"]').length).toBeGreaterThan(0)

    act(() => release())

    expect(await screen.findAllByRole('listitem')).toHaveLength(2)
  })

  it('shows the error page when the list cannot be read', async () => {
    worker.use(
      http.get('/api/v1/me', () => HttpResponse.json(meAnswer)),
      http.get('/api/v1/shows', () =>
        HttpResponse.json(
          {
            code: 'INTERNAL_ERROR',
            message: 'Internal error',
            status: 500,
            override: false,
            errors: [],
          },
          { status: 500, headers: { 'X-Request-ID': 'req-123' } },
        ),
      ),
    )
    renderApp('/shows')

    expect(
      await screen.findByRole(
        'heading',
        { name: 'Something went wrong on our side' },
        { timeout: 4000 },
      ),
    ).toBeTruthy()
    await waitFor(() => expect(screen.getByText('req-123')).toBeTruthy())
  })
})
