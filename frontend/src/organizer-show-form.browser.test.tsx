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

const newId = '0b1c8f0e-5a4d-4c55-9a3e-6a2a0e8f7c01'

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

const saved = {
  id: newId,
  venueId: venuesAnswer.data[0]?.id,
  name: 'Midnight Ragas',
  performer: 'Arijit Singh',
  description: null,
  startsAt: '2026-12-05T20:30:00Z',
  bookingOpensAt: '2026-11-25T04:30:00Z',
  bookingClosesAt: '2026-12-05T20:30:00Z',
  refundDeadline: '2026-12-01T00:00:00Z',
  ticketLimit: 4,
  queueEnabled: false,
  status: 'published',
  version: 1,
  scheduleChangedAt: null,
  cancelledAt: null,
  createdAt: '2026-11-20T09:00:00Z',
  updatedAt: '2026-11-20T09:00:00Z',
  blocks: [
    {
      id: '11111111-1111-4111-8111-111111111111',
      name: 'Gold',
      rowCount: 10,
      seatsPerRow: 20,
      price: '2500.00',
    },
  ],
}

// A create that answers when the test lets it.
function createApi(answer: () => Response = () => HttpResponse.json(saved, { status: 201 })) {
  const state = { bodies: [] as unknown[], release: () => {} }
  const held = new Promise<void>((resolve) => {
    state.release = resolve
  })
  worker.use(
    http.post('/api/v1/organizer/shows', async ({ request }) => {
      state.bodies.push(await request.json())
      await held
      return answer()
    }),
  )
  return state
}

const user = userEvent.setup()
const field = (name: string) => screen.getByLabelText(name)
const button = (name: string) => screen.getByRole('button', { name })
const blockNames = () =>
  screen.getAllByLabelText('Section name').map((input) => (input as HTMLInputElement).value)

async function openForm() {
  const app = renderApp('/organizer/shows/new')
  await screen.findByLabelText('Show name')
  return app
}

async function fillForm() {
  await user.selectOptions(field('Venue'), venuesAnswer.data[0]?.id ?? '')
  await user.type(field('Show name'), 'Midnight Ragas')
  await user.type(field('Performer'), 'Arijit Singh')
  await user.type(field('Show starts'), '2026-12-06T02:00')
  await user.type(field('Booking opens'), '2026-11-25T10:00')
  await user.type(field('Refund deadline'), '2026-12-01T05:30')
  await user.type(field('Section name'), 'Gold')
  await user.type(field('Price per seat (₹)'), '2500')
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
    http.get(`/api/v1/venues/${saved.venueId}`, () => HttpResponse.json(venuesAnswer.data[0])),
  )
  worker.use(...salesHandlers)
})

describe('the new Show form', () => {
  it('adds, reorders and removes Blocks by keyboard, with the Seat count following', async () => {
    await openForm()
    await user.type(field('Section name'), 'Gold')

    button('Add a section').focus()
    await user.keyboard('{Enter}')
    await user.type(screen.getAllByLabelText('Section name')[1] as HTMLElement, 'Silver')
    expect(screen.getByRole('status').textContent).toBe('Seats in total: 400 of at most 15,000')

    button('Move up section 2').focus()
    await user.keyboard('{Enter}')
    expect(blockNames()).toEqual(['Silver', 'Gold'])

    button('Remove section 1').focus()
    await user.keyboard('{Enter}')
    expect(blockNames()).toEqual(['Gold'])
    expect(screen.getByRole('status').textContent).toBe('Seats in total: 200 of at most 15,000')
    expect(screen.getByRole('img', { name: 'Preview of the sections' })).toBeTruthy()
  })

  it('refuses more than 15,000 Seats before sending', async () => {
    const api = createApi()
    await openForm()
    await fillForm()
    await user.clear(field('Rows'))
    await user.type(field('Rows'), '26')
    await user.clear(field('Seats per row'))
    await user.type(field('Seats per row'), '200')
    // 26 × 200 = 5,200 a Block: three of them are 15,600.
    await user.click(button('Add a section'))
    await user.click(button('Add a section'))
    for (const index of [1, 2]) {
      const nth = (name: string) => screen.getAllByLabelText(name)[index] as HTMLElement
      await user.type(nth('Section name'), `Block ${index}`)
      await user.clear(nth('Rows'))
      await user.type(nth('Rows'), '26')
      await user.clear(nth('Seats per row'))
      await user.type(nth('Seats per row'), '200')
      await user.type(nth('Price per seat (₹)'), '100')
    }

    await user.click(button('Create the show'))

    expect((await screen.findAllByText('A show holds at most 15,000 seats.')).length).toBe(1)
    expect(api.bodies).toHaveLength(0)
  })

  it('sends once, in UTC, with empty text as null, and opens the overview', async () => {
    const api = createApi()
    const { router } = await openForm()
    await fillForm()

    await user.click(button('Create the show'))
    await waitFor(() => expect(button('Create the show').ariaDisabled).toBe('true'))
    await user.click(button('Create the show'))
    api.release()

    await waitFor(() => expect(router.state.location.pathname).toBe(`/organizer/shows/${newId}`))
    expect(api.bodies).toEqual([
      {
        venueId: venuesAnswer.data[0]?.id,
        name: 'Midnight Ragas',
        performer: 'Arijit Singh',
        description: null,
        startsAt: '2026-12-05T20:30:00.000Z',
        bookingOpensAt: '2026-11-25T04:30:00.000Z',
        bookingClosesAt: null,
        refundDeadline: '2026-12-01T00:00:00.000Z',
        ticketLimit: 4,
        queueEnabled: false,
        blocks: [{ name: 'Gold', rowCount: 10, seatsPerRow: 20, price: '2500' }],
      },
    ])
  })

  it('shows a refusal that names no field at the top, announced', async () => {
    const api = createApi(() =>
      HttpResponse.json(
        {
          code: 'VALIDATION_FAILED',
          message: 'Refused',
          status: 400,
          errors: [{ field: 'blocks.0.name', error: 'is taken' }],
          override: false,
          action: null,
        },
        { status: 400 },
      ),
    )
    await openForm()
    await fillForm()
    await user.click(button('Create the show'))
    api.release()

    expect((await screen.findByRole('alert')).textContent).toBe('blocks.0.name: is taken')
  })

  it('asks before a typed form is left', async () => {
    const { router } = await openForm()
    await user.type(field('Show name'), 'Half')

    void router.navigate({ to: '/organizer/shows' })

    expect(await screen.findByRole('alertdialog', { name: 'Leave this form?' })).toBeTruthy()
    expect(router.state.location.pathname).toBe('/organizer/shows/new')
  })
})
