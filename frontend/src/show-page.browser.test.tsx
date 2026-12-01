import { createMemoryHistory } from '@tanstack/react-router'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { AppRouter } from '@/components/app-router'
import { configureApi } from '@/lib/api'
import { createQueryClient } from '@/lib/query-client'
import { createAppRouter } from '@/router'
import { meAnswer, showAnswer, showsAnswer, venuesAnswer } from '@/test/answers'
import { fakeClerk } from '@/test/fake-clerk'
import { worker } from '@/test/worker'

vi.mock('@clerk/react', async () => (await import('@/test/fake-clerk')).fakeClerkModule)

const id = showAnswer.id
// Before booking opens (04:30 UTC on 25 Nov): 1 day, 2 hours, 3 minutes and 4 seconds before.
const serverTime = Date.parse('2026-11-24T02:26:56Z')

function serve(show: object = {}, me: object = {}) {
  const dated = { headers: { Date: new Date(serverTime).toUTCString() } }
  worker.use(
    http.get('/api/v1/me', () => HttpResponse.json({ ...meAnswer, ...me }, dated)),
    http.get(`/api/v1/shows/${id}`, () => HttpResponse.json({ ...showAnswer, ...show }, dated)),
  )
}

function renderApp(path = `/shows/${id}`) {
  const queryClient = createQueryClient()
  queryClient.setDefaultOptions({ queries: { retry: false } })
  const router = createAppRouter({
    queryClient,
    history: createMemoryHistory({ initialEntries: [path] }),
  })
  render(<AppRouter router={router} />)
  return router
}

const title = () => screen.findByRole('heading', { level: 1, name: 'Midnight Ragas' })
const button = (name: string | RegExp) => screen.getByRole('button', { name }) as HTMLButtonElement
const open = { bookingOpensAt: '2026-11-01T04:30:00Z' }

beforeEach(() => {
  configureApi()
  fakeClerk.reset()
  fakeClerk.set({ isSignedIn: true })
})
afterEach(() => vi.useRealTimers())

describe('the Show page', () => {
  it('shows the Venue, the time in India and the Blocks with prices in rupees', async () => {
    serve()
    renderApp()
    await title()

    expect(screen.getByText('Jio World Garden, Mumbai')).toBeTruthy()
    expect(screen.getByText('6 Dec 2026, 2:00 am')).toBeTruthy()
    expect(screen.getByText('An evening of ragas.')).toBeTruthy()
    const rows = screen.getAllByRole('row').map((row) => row.textContent)
    expect(rows.slice(1)).toEqual(['Gold₹2,500.00', 'Silver₹999.50'])
    expect(document.title).toBe('Midnight Ragas · Rowlight')
  })

  it('names its Poster', async () => {
    worker.use(http.get('/posters/large.webp', () => new HttpResponse(null)))
    serve({ poster: { large: '/posters/large.webp', small: '/posters/small.webp' } })
    renderApp()
    await title()

    const poster = screen.getByRole('img', { name: 'Poster for Midnight Ragas' })
    expect(poster.getAttribute('src')).toBe('/posters/large.webp')
    expect(poster.getAttribute('loading')).toBe('eager')
  })

  // The device clock is a year ahead: only the server's `Date` header can give the right countdown.
  it('counts down to the opening by the server clock', async () => {
    vi.useFakeTimers({ toFake: ['Date'], now: Date.parse('2027-11-24T00:00:00Z') })
    serve()
    renderApp()
    await title()

    expect(button('Booking opens 25 Nov 2026, 10:00 am').disabled).toBe(true)
    await waitFor(() => expect(screen.getByRole('timer').textContent).toBe('1 day 02:03:04'))
  })

  // The API sends fractions of a second.
  it('counts in whole seconds when the opening has a fraction', async () => {
    serve({
      bookingOpensAt: '2099-11-25T04:30:00.123456Z',
      bookingClosesAt: '2099-12-05T20:30:00Z',
      startsAt: '2099-12-05T20:30:00Z',
    })
    renderApp()

    const timer = await screen.findByRole('timer')
    expect(timer.textContent).toMatch(/^\d+ days \d\d:\d\d:\d\d$/)
  })

  it('names the queue opening, 30 minutes before booking', async () => {
    serve({ queueEnabled: true })
    renderApp()
    await title()

    expect(button('The queue opens 25 Nov 2026, 9:30 am').disabled).toBe(true)
  })

  it('offers "Pick seats" to a Buyer as a link to the seat map', async () => {
    serve(open)
    renderApp()
    await title()

    expect(screen.getByRole('link', { name: 'Pick seats' }).getAttribute('href')).toBe(
      '/shows/0b1c8f0e-5a4d-4c55-9a3e-6a2a0e8f7c01/seats',
    )
    expect(screen.queryByRole('timer')).toBeNull()
  })

  it('offers "Join the queue" to a Buyer', async () => {
    serve({ ...open, queueEnabled: true })
    renderApp()
    await title()

    expect(screen.getByRole('link', { name: 'Join the queue' }).getAttribute('href')).toMatch(
      /^\/shows\/[0-9a-f-]+\/queue$/,
    )
    expect(screen.queryByRole('timer')).toBeNull()
  })

  it('says booking is closed', async () => {
    serve({ ...open, bookingClosesAt: '2026-11-02T04:30:00Z' })
    renderApp()
    await title()

    expect(button('Booking closed').disabled).toBe(true)
  })

  it('shows the banner and no action for a cancelled Show', async () => {
    serve({ ...open, status: 'cancelled' })
    renderApp()
    await title()

    expect(
      screen.getByText('This show is cancelled. Ticket holders get a full refund.'),
    ).toBeTruthy()
    expect(screen.queryByRole('button', { name: /seats|queue|Booking/ })).toBeNull()
  })

  it('shows an Organizer the action, disabled, with the reason', async () => {
    serve(open, { role: 'organizer', organizerProfileStatus: 'approved' })
    renderApp()
    await title()

    const action = button('Pick seats')
    expect(action.getAttribute('aria-disabled')).toBe('true')
    const reason = document.getElementById(action.getAttribute('aria-describedby') ?? '')
    expect(reason?.textContent).toBe('Sign in with a ticket-buying account to book')
  })

  it.each([
    ['a Show that is gone', `/shows/${id}`],
    ['an address that is no Show', '/shows/not-a-show'],
  ])('says so inside the page for %s', async (_case, path) => {
    worker.use(
      http.get('/api/v1/me', () => HttpResponse.json(meAnswer)),
      http.get(`/api/v1/shows/${id}`, () =>
        HttpResponse.json(
          {
            code: 'SHOW_NOT_FOUND',
            message: 'Show not found',
            status: 404,
            override: false,
            errors: [],
            action: null,
          },
          { status: 404 },
        ),
      ),
      // What the API answers for an ID that is no UUID.
      http.get('/api/v1/shows/not-a-show', () =>
        HttpResponse.json(
          {
            code: 'VALIDATION_FAILED',
            message: 'Some fields are not valid',
            status: 400,
            override: false,
            errors: [{ field: 'showId', error: 'Input should be a valid UUID' }],
            action: null,
          },
          { status: 400 },
        ),
      ),
    )
    renderApp(path)

    expect(
      await screen.findByRole('heading', { level: 1, name: 'This show no longer exists' }),
    ).toBeTruthy()
    expect(screen.getByRole('link', { name: 'See all shows' }).getAttribute('href')).toBe('/shows')
  })

  it('is reached from its card on the Show list', async () => {
    serve()
    worker.use(
      http.get('/api/v1/shows', () => HttpResponse.json(showsAnswer)),
      http.get('/api/v1/venues', () => HttpResponse.json(venuesAnswer)),
    )
    const router = renderApp('/shows')
    const user = userEvent.setup()

    await user.click(await screen.findByRole('link', { name: 'Midnight Ragas' }))

    await title()
    expect(router.state.location.pathname).toBe(`/shows/${id}`)
  })
})
