import { createMemoryHistory } from '@tanstack/react-router'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AppRouter } from '@/components/app-router'
import { configureApi } from '@/lib/api'
import { createQueryClient } from '@/lib/query-client'
import { createAppRouter } from '@/router'
import { meAnswer, venuesAnswer } from '@/test/answers'
import { fakeClerk } from '@/test/fake-clerk'
import { salesHandlers } from '@/test/sales-handlers'
import { worker } from '@/test/worker'

vi.mock('@clerk/react', async () => (await import('@/test/fake-clerk')).fakeClerkModule)

const showId = '0b1c8f0e-5a4d-4c55-9a3e-6a2a0e8f7c01'
const venueId = venuesAnswer.data[0]?.id

// `GET /api/v1/organizer/shows/{showId}`: starts 02:00 on 6 Dec 2099 in India, booking not open yet.
const show = {
  id: showId,
  venueId,
  name: 'Midnight Ragas',
  performer: 'Arijit Singh',
  description: 'An evening of ragas.',
  startsAt: '2099-12-05T20:30:00Z',
  bookingOpensAt: '2099-11-25T04:30:00Z',
  bookingClosesAt: '2099-12-05T20:30:00Z',
  refundDeadline: '2099-12-01T00:00:00Z',
  ticketLimit: 4,
  queueEnabled: false,
  status: 'published',
  version: 3,
  scheduleChangedAt: null,
  cancelledAt: null,
  createdAt: '2026-11-20T09:00:00Z',
  updatedAt: '2026-11-20T09:00:00Z',
  blocks: [
    {
      id: '11111111-1111-4111-8111-111111111111',
      name: 'Gold',
      rowCount: 5,
      seatsPerRow: 20,
      price: '2500.00',
    },
  ],
}
const opened = { ...show, bookingOpensAt: '2026-01-01T04:30:00Z' }

function renderApp() {
  const queryClient = createQueryClient()
  queryClient.setDefaultOptions({ queries: { retry: false } })
  const router = createAppRouter({
    queryClient,
    history: createMemoryHistory({ initialEntries: [`/organizer/shows/${showId}/edit`] }),
  })
  render(<AppRouter router={router} />)
  return { router }
}

const withEtag = (body: typeof show) =>
  HttpResponse.json(body, { headers: { ETag: `"${body.version}"` } })

// One Show whose version moves when `stored` is replaced; a PATCH with an old version is refused, as the API does.
function showApi(first = show) {
  const state = {
    stored: first,
    patches: [] as { ifMatch: string | null; body: unknown }[],
  }
  worker.use(
    http.get(`/api/v1/organizer/shows/${showId}`, () => withEtag(state.stored)),
    http.patch(`/api/v1/organizer/shows/${showId}`, async ({ request }) => {
      const ifMatch = request.headers.get('If-Match')
      state.patches.push({ ifMatch, body: await request.json() })
      if (ifMatch !== `"${state.stored.version}"`) {
        const refused = { code: 'SHOW_CHANGED', message: 'stale', status: 412, errors: [] }
        return HttpResponse.json({ ...refused, override: false, action: null }, { status: 412 })
      }
      return withEtag(state.stored)
    }),
  )
  return state
}

const user = userEvent.setup()
const field = (name: string) => screen.getByLabelText(name, { exact: true })
const value = (name: string) => (field(name) as HTMLInputElement).value
const save = () => screen.getByRole('button', { name: 'Save the changes' })

async function openForm() {
  const app = renderApp()
  await screen.findByLabelText('Show name', { exact: true })
  return app
}

beforeEach(() => {
  configureApi()
  fakeClerk.reset()
  fakeClerk.set({ isSignedIn: true })
  worker.use(
    http.get('/api/v1/me', () =>
      HttpResponse.json({ ...meAnswer, role: 'organizer', organizerProfileStatus: 'approved' }),
    ),
    http.get('/api/v1/venues', () => HttpResponse.json(venuesAnswer)),
    http.get(`/api/v1/venues/${venueId}`, () => HttpResponse.json(venuesAnswer.data[0])),
  )
  worker.use(...salesHandlers)
})

describe('the Show form on an existing Show', () => {
  it('opens with the stored values in India time and sends only what changed', async () => {
    const api = showApi()
    const { router } = await openForm()
    expect(value('Show starts')).toBe('2099-12-06T02:00')

    await user.clear(field('Description (optional)'))
    await user.clear(field('Show name'))
    await user.type(field('Show name'), 'Dawn Ragas')
    await user.click(save())

    await waitFor(() => expect(router.state.location.pathname).toBe(`/organizer/shows/${showId}`))
    expect(api.patches).toEqual([
      { ifMatch: '"3"', body: { name: 'Dawn Ragas', description: null } },
    ])
  })

  it('locks the fields that are fixed once booking opens, and refuses an earlier start', async () => {
    const api = showApi(opened)
    await openForm()

    expect(field('Venue').matches(':disabled')).toBe(true)
    expect(field('Price per Seat (₹)').matches(':disabled')).toBe(true)
    expect(field('Refund deadline').matches(':disabled')).toBe(true)
    expect(field('Show name').matches(':disabled')).toBe(false)
    expect(screen.getAllByText('Fixed once booking opens').length).toBeGreaterThan(0)

    await user.clear(field('Show starts'))
    await user.type(field('Show starts'), '2099-12-06T01:59')
    await user.click(save())
    expect(await screen.findByText('The Show can only move later.')).toBeTruthy()
    expect(api.patches).toHaveLength(0)

    await user.clear(field('Show starts'))
    await user.type(field('Show starts'), '2099-12-07T02:00')
    await user.click(save())
    await waitFor(() =>
      expect(api.patches).toEqual([
        { ifMatch: '"3"', body: { startsAt: '2099-12-06T20:30:00.000Z' } },
      ]),
    )
  })

  it('keeps the typed values on a stale edit until the Organizer reloads', async () => {
    const api = showApi()
    await openForm()
    api.stored = { ...show, version: 4, performer: 'Prateek Kuhad' }

    await user.clear(field('Show name'))
    await user.type(field('Show name'), 'Dawn Ragas')
    await user.click(save())

    const dialog = await screen.findByRole('alertdialog', { name: 'This Show changed' })
    expect(dialog.textContent).toContain('Reload it to see the latest version')
    expect(value('Show name')).toBe('Dawn Ragas')

    await user.click(screen.getByRole('button', { name: 'Reload' }))
    await waitFor(() => expect(value('Performer')).toBe('Prateek Kuhad'))
    expect(value('Show name')).toBe('Midnight Ragas')

    await user.type(field('Show name'), ' II')
    await user.click(save())
    await waitFor(() => expect(api.patches.at(-1)?.ifMatch).toBe('"4"'))
  })
})
