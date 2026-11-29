import { createMemoryHistory } from '@tanstack/react-router'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { AppRouter } from '@/components/app-router'
import { configureApi } from '@/lib/api'
import { createQueryClient } from '@/lib/query-client'
import { createAppRouter } from '@/router'
import { strings } from '@/strings'
import { meAnswer, showAnswer, venuesAnswer } from '@/test/answers'
import { fakeClerk } from '@/test/fake-clerk'
import { salesHandlers } from '@/test/sales-handlers'
import { worker } from '@/test/worker'

vi.mock('@clerk/react', async () => (await import('@/test/fake-clerk')).fakeClerkModule)

const showId = showAnswer.id
const ownShow = {
  ...showAnswer,
  venueId: showAnswer.venue.id,
  version: 1,
  scheduleChangedAt: null,
  cancelledAt: null,
  createdAt: '2026-11-20T09:00:00Z',
  updatedAt: '2026-11-20T09:00:00Z',
}
// A 1 × 1 picture, so an `<img>` of it loads.
const picture = (colour: string) =>
  `data:image/svg+xml,<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1" fill="${colour}"/>`
const old = { large: picture('red'), small: picture('red') }
const fresh = { large: picture('blue'), small: picture('blue') }

const FIVE_MB = 5_242_880
const file = (size: number, type = 'image/png') =>
  new File([new Uint8Array(size)], 'poster', { type })

function renderApp() {
  const queryClient = createQueryClient()
  queryClient.setDefaultOptions({ queries: { retry: false } })
  const router = createAppRouter({
    queryClient,
    history: createMemoryHistory({ initialEntries: [`/organizer/shows/${showId}`] }),
  })
  render(<AppRouter router={router} />)
}

function posterApi(answer: () => Response = () => HttpResponse.json(fresh)) {
  const state = { sent: [] as { type: string | null; size: number }[], release: () => {} }
  const held = new Promise<void>((resolve) => {
    state.release = resolve
  })
  worker.use(
    http.get(`/api/v1/shows/${showId}`, () => HttpResponse.json({ ...showAnswer, poster: old })),
    http.put(`/api/v1/organizer/shows/${showId}/poster`, async ({ request }) => {
      const size = (await request.arrayBuffer()).byteLength
      state.sent.push({ type: request.headers.get('Content-Type'), size })
      await held
      return answer()
    }),
  )
  return state
}

const user = userEvent.setup({ applyAccept: false })
const input = () => screen.findByLabelText('New Poster (JPEG, PNG or WebP, at most 5 MB)')
const current = () => screen.getByRole('img', { name: `Poster for ${ownShow.name}` })
const upload = () => screen.findByRole('button', { name: 'Upload this Poster' })

beforeEach(() => {
  configureApi()
  fakeClerk.reset()
  fakeClerk.set({ isSignedIn: true })
  worker.use(
    http.get('/api/v1/me', () =>
      HttpResponse.json({ ...meAnswer, role: 'organizer', organizerProfileStatus: 'approved' }),
    ),
    http.get(`/api/v1/organizer/shows/${showId}`, () => HttpResponse.json(ownShow)),
    http.get(`/api/v1/venues/${ownShow.venueId}`, () => HttpResponse.json(venuesAnswer.data[0])),
  )
  worker.use(...salesHandlers)
})
afterEach(() => vi.restoreAllMocks())

describe('the Poster upload', () => {
  it.each([
    [file(10, 'image/gif'), 'Choose a JPEG, PNG or WebP picture.'],
    [file(FIVE_MB + 1), 'This file is too large. The limit is 5 MB.'],
  ])('refuses a wrong file before anything is sent (%#)', async (chosen, message) => {
    const api = posterApi()
    renderApp()

    await user.upload(await input(), chosen)

    expect((await screen.findByRole('alert')).textContent).toBe(message)
    expect(screen.queryByRole('button', { name: 'Upload this Poster' })).toBeNull()
    expect(api.sent).toHaveLength(0)
  })

  it('sends exactly 5 MB, and keeps the old Poster until the answer', async () => {
    const api = posterApi()
    renderApp()
    await user.upload(await input(), file(FIVE_MB))
    expect(await screen.findByRole('img', { name: 'The picture you chose' })).toBeTruthy()

    await user.click(await upload())
    expect(await screen.findByRole('progressbar', { name: 'Uploading the Poster' })).toBeTruthy()
    await waitFor(() => expect(api.sent).toEqual([{ type: 'image/png', size: FIVE_MB }]))
    expect(current().getAttribute('src')).toBe(old.large)

    api.release()
    await waitFor(() => expect(current().getAttribute('src')).toBe(fresh.large))
    expect(screen.queryByRole('progressbar')).toBeNull()
  })

  it.each([
    [413, 'PAYLOAD_TOO_LARGE', 'This file is too large. The limit is 5 MB.'],
    [503, 'POSTERS_UNAVAILABLE', 'Posters cannot be uploaded right now. Try again later.'],
  ])('says what a %i means and keeps the old Poster', async (status, code, message) => {
    const api = posterApi(() =>
      HttpResponse.json(
        { code, message: code, status, errors: [], override: false, action: null },
        { status },
      ),
    )
    renderApp()
    await user.upload(await input(), file(10))
    await user.click(await upload())
    api.release()

    expect((await screen.findByRole('alert')).textContent).toBe(message)
    expect(current().getAttribute('src')).toBe(old.large)
  })

  it('keeps the rest of the page when the Poster part crashes, with Try again', async () => {
    posterApi()
    const real = strings.poster.choose
    Object.defineProperty(strings.poster, 'choose', {
      configurable: true,
      get: () => {
        throw new Error('boom')
      },
    })
    vi.spyOn(console, 'error').mockImplementation(() => {})
    renderApp()

    const again = await screen.findByRole('button', { name: 'Try again' })
    expect(screen.getByRole('heading', { level: 1, name: ownShow.name })).toBeTruthy()

    Object.defineProperty(strings.poster, 'choose', { configurable: true, value: real })
    await user.click(again)
    expect(await input()).toBeTruthy()
  })
})
