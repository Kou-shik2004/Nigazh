import { createMemoryHistory } from '@tanstack/react-router'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { showsBrowseShowsQueryKey, showsReadShowQueryKey } from '@/client/@tanstack/react-query.gen'
import { AppRouter } from '@/components/app-router'
import { configureApi } from '@/lib/api'
import { createQueryClient } from '@/lib/query-client'
import { createAppRouter } from '@/router'
import { meAnswer, showAnswer, showsAnswer, venuesAnswer } from '@/test/answers'
import { fakeClerk } from '@/test/fake-clerk'
import { salesHandlers } from '@/test/sales-handlers'
import { worker } from '@/test/worker'

vi.mock('@clerk/react', async () => (await import('@/test/fake-clerk')).fakeClerkModule)

const showId = showAnswer.id
const venue = venuesAnswer.data[0]

// `GET /api/v1/organizer/shows/{showId}`: the Organizer's own view of the Show.
const ownShow = {
  id: showId,
  venueId: venue?.id,
  name: 'Midnight Ragas',
  performer: 'Arijit Singh',
  description: 'An evening of ragas.',
  startsAt: showAnswer.startsAt,
  bookingOpensAt: showAnswer.bookingOpensAt,
  bookingClosesAt: showAnswer.bookingClosesAt,
  refundDeadline: showAnswer.refundDeadline,
  ticketLimit: 4,
  queueEnabled: false,
  status: 'published',
  version: 1,
  scheduleChangedAt: null,
  cancelledAt: null,
  createdAt: '2026-11-20T09:00:00Z',
  updatedAt: '2026-11-20T09:00:00Z',
  blocks: showAnswer.blocks,
}

const card = { ...showsAnswer.data[0], posterUrl: undefined, status: 'published' }

function numbered(data: object[], page = 1, totalPages = data.length ? 1 : 0, total = data.length) {
  return { data, page, limit: 20, total, totalPages }
}

function refusal(status: number, code: string) {
  return HttpResponse.json(
    { code, message: code, status, errors: [], override: false, action: null },
    { status },
  )
}

function renderApp(path: string) {
  const queryClient = createQueryClient()
  queryClient.setDefaultOptions({ queries: { retry: false } })
  const router = createAppRouter({
    queryClient,
    history: createMemoryHistory({ initialEntries: [path] }),
  })
  render(<AppRouter router={router} />)
  return { router, queryClient }
}

// The API of one Show whose cancel changes what every later read answers.
function ownShowApi() {
  const state = { status: 'published', listReads: 0, cancels: 0 }
  worker.use(
    http.get('/api/v1/organizer/shows', () => {
      state.listReads += 1
      return HttpResponse.json(numbered([{ ...card, status: state.status }]))
    }),
    http.get(`/api/v1/organizer/shows/${showId}`, () =>
      HttpResponse.json({ ...ownShow, status: state.status }),
    ),
    http.get(`/api/v1/venues/${venue?.id}`, () => HttpResponse.json(venue)),
    http.post(`/api/v1/organizer/shows/${showId}/cancellation`, () => {
      state.cancels += 1
      state.status = 'cancelled'
      return HttpResponse.json({ ...ownShow, status: 'cancelled' })
    }),
  )
  return state
}

const askButton = () => screen.findByRole('button', { name: 'Cancel this show' })
const confirmButton = () => screen.getByRole('button', { name: 'Yes, cancel the show' })

beforeEach(() => {
  configureApi()
  fakeClerk.reset()
  fakeClerk.set({ isSignedIn: true })
  worker.use(
    http.get('/api/v1/me', () =>
      HttpResponse.json({ ...meAnswer, role: 'organizer', organizerProfileStatus: 'approved' }),
    ),
  )
  worker.use(...salesHandlers)
})

describe("the Organizer's Shows table", () => {
  it('lists each Show with its Venue, India time and status, linked to its overview', async () => {
    ownShowApi()
    renderApp('/organizer/shows')

    const link = await screen.findByRole('link', { name: 'Midnight Ragas' })

    expect(link.getAttribute('href')).toBe(`/organizer/shows/${showId}`)
    const row = link.closest('tr')?.textContent ?? ''
    expect(row).toContain('Jio World Garden, Mumbai')
    expect(row).toContain('6 Dec 2026')
    expect(row).toContain('On sale')
  })

  it('asks for the page named in the URL and links to the pages around it', async () => {
    const asked: (string | null)[] = []
    worker.use(
      http.get('/api/v1/organizer/shows', ({ request }) => {
        asked.push(new URL(request.url).searchParams.get('page'))
        return HttpResponse.json(numbered([card], 2, 3, 41))
      }),
    )
    renderApp('/organizer/shows?page=2')

    expect(await screen.findByText('Page 2 of 3, 41 shows')).toBeTruthy()
    expect(asked).toContain('2')
    expect(screen.getByRole('link', { name: 'Next page' }).getAttribute('href')).toBe(
      '/organizer/shows?page=3',
    )
  })

  it('leads an Organizer with no Shows to the new Show form', async () => {
    worker.use(http.get('/api/v1/organizer/shows', () => HttpResponse.json(numbered([]))))
    renderApp('/organizer/shows')

    expect(await screen.findByText('No shows yet')).toBeTruthy()
    const create = screen.getByRole('link', { name: 'Create your first show' })
    expect(create.getAttribute('href')).toBe('/organizer/shows/new')
  })
})

describe('the Show overview', () => {
  it("shows the Show's details and links to edit and to the Buyer list", async () => {
    ownShowApi()
    renderApp(`/organizer/shows/${showId}`)

    expect(await screen.findByRole('heading', { level: 1, name: 'Midnight Ragas' })).toBeTruthy()
    expect(await screen.findByText('Jio World Garden, Mumbai')).toBeTruthy()
    expect(screen.getByRole('row', { name: /Gold/ }).textContent).toContain('₹2,500.00')
    expect(screen.getByRole('link', { name: 'Edit' }).getAttribute('href')).toBe(
      `/organizer/shows/${showId}/edit`,
    )
    expect(screen.getByRole('link', { name: 'Who booked' }).getAttribute('href')).toBe(
      `/organizer/shows/${showId}/buyers`,
    )
  })

  it('asks before cancelling, and sends nothing when the Show is kept', async () => {
    const state = ownShowApi()
    renderApp(`/organizer/shows/${showId}`)
    const user = userEvent.setup()

    await user.click(await askButton())
    const dialog = await screen.findByRole('alertdialog', { name: 'Cancel this show?' })
    expect(dialog.textContent).toContain(
      'Booking stops, every ticket holder gets a full refund, and this cannot be undone.',
    )
    await user.click(screen.getByRole('button', { name: 'Keep the show' }))

    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())
    expect(state.cancels).toBe(0)
  })

  it('stays open and cannot be left or sent twice while the cancel is on its way', async () => {
    ownShowApi()
    let sent = 0
    let release = () => {}
    const held = new Promise<void>((resolve) => {
      release = resolve
    })
    worker.use(
      http.post(`/api/v1/organizer/shows/${showId}/cancellation`, async () => {
        sent += 1
        await held
        return HttpResponse.json({ ...ownShow, status: 'cancelled' })
      }),
    )
    renderApp(`/organizer/shows/${showId}`)
    const user = userEvent.setup()
    await user.click(await askButton())

    await user.click(confirmButton())
    await waitFor(() => expect(confirmButton().getAttribute('aria-busy')).toBe('true'))
    await user.click(confirmButton())
    await user.keyboard('{Escape}')

    expect(screen.getByRole('button', { name: 'Keep the show' })).toHaveProperty('disabled', true)
    expect(screen.getByRole('alertdialog')).toBeTruthy()
    expect(sent).toBe(1)
    release()
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())
  })

  it('shows the Show cancelled afterwards, and drops every cached copy of it', async () => {
    const state = ownShowApi()
    const { router, queryClient } = renderApp('/organizer/shows')
    const user = userEvent.setup()
    // The table and the public copies are read, and cached, before the cancel.
    await screen.findByRole('link', { name: 'Midnight Ragas' })
    queryClient.setQueryData(showsBrowseShowsQueryKey(), numbered([card]))
    queryClient.setQueryData(showsReadShowQueryKey({ path: { showId } }), showAnswer)
    await user.click(screen.getByRole('link', { name: 'Midnight Ragas' }))
    await user.click(await askButton())

    await user.click(confirmButton())

    expect(await screen.findByText('This show is cancelled.')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Cancel this show' })).toBeNull()
    expect(queryClient.getQueryState(showsBrowseShowsQueryKey())?.isInvalidated).toBe(true)
    expect(
      queryClient.getQueryState(showsReadShowQueryKey({ path: { showId } }))?.isInvalidated,
    ).toBe(true)
    const reads = state.listReads
    await router.navigate({ to: '/organizer/shows' })
    await waitFor(() =>
      expect(screen.getByRole('row', { name: /Midnight/ }).textContent).toContain('Cancelled'),
    )
    expect(state.listReads).toBeGreaterThan(reads)
  })

  it("says a refusal in the dialog and not as a toast, then shows the Show's real state", async () => {
    const state = ownShowApi()
    worker.use(
      http.post(`/api/v1/organizer/shows/${showId}/cancellation`, () => {
        state.status = 'cancelled'
        return refusal(409, 'SHOW_ALREADY_CANCELLED')
      }),
    )
    renderApp(`/organizer/shows/${showId}`)
    const user = userEvent.setup()
    await user.click(await askButton())

    await user.click(confirmButton())

    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toBe('This show is already cancelled.')
    expect(screen.getByRole('alertdialog').contains(alert)).toBe(true)
    expect(screen.getAllByText('This show is already cancelled.')).toHaveLength(1)
    await user.click(screen.getByRole('button', { name: 'Keep the show' }))
    expect(await screen.findByText('This show is cancelled.')).toBeTruthy()
  })

  it('says another Organizer’s Show, or a removed one, no longer exists', async () => {
    worker.use(http.get(`/api/v1/organizer/shows/${showId}`, () => refusal(404, 'SHOW_NOT_FOUND')))
    renderApp(`/organizer/shows/${showId}`)

    expect(
      await screen.findByRole('heading', { level: 1, name: 'This show no longer exists' }),
    ).toBeTruthy()
  })
})

describe('what can go wrong around the Organizer pages', () => {
  it('goes to the last page when the URL names one past it', async () => {
    worker.use(
      http.get('/api/v1/organizer/shows', ({ request }) => {
        const page = Number(new URL(request.url).searchParams.get('page') ?? 1)
        return HttpResponse.json(numbered(page === 1 ? [card] : [], page, 1, 1))
      }),
    )
    const { router } = renderApp('/organizer/shows?page=3')

    expect(await screen.findByRole('link', { name: 'Midnight Ragas' })).toBeTruthy()
    expect(router.state.location.href).toBe('/organizer/shows')
  })

  it('says why the Venue is missing, and reads it again when asked', async () => {
    ownShowApi()
    worker.use(
      http.get(`/api/v1/venues/${venue?.id}`, () => refusal(429, 'RATE_LIMITED'), { once: true }),
    )
    renderApp(`/organizer/shows/${showId}`)
    const user = userEvent.setup()

    expect((await screen.findByRole('alert')).textContent).toBe(
      'Too many tries. Wait a moment and try again.',
    )
    await user.click(screen.getByRole('button', { name: 'Try again' }))

    expect(await screen.findByText('Jio World Garden, Mumbai')).toBeTruthy()
  })
})
