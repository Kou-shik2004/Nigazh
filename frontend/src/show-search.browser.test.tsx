import { focusManager } from '@tanstack/react-query'
import { createMemoryHistory } from '@tanstack/react-router'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { delay, http, HttpResponse } from 'msw'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { AppRouter } from '@/components/app-router'
import { configureApi } from '@/lib/api'
import { createQueryClient } from '@/lib/query-client'
import { createAppRouter } from '@/router'
import { meAnswer, noShowsAnswer, showsAnswer, venuesAnswer } from '@/test/answers'
import { fakeClerk } from '@/test/fake-clerk'
import { must } from '@/test/helpers'
import { worker } from '@/test/worker'

vi.mock('@clerk/react', async () => (await import('@/test/fake-clerk')).fakeClerkModule)

type Answer = (query: URLSearchParams) => Response | Promise<Response>

const wait = (milliseconds: number) => new Promise((done) => setTimeout(done, milliseconds))

function serve(answer: Answer = () => HttpResponse.json(showsAnswer)) {
  const queries: string[] = []
  worker.use(
    http.get('/api/v1/me', () => HttpResponse.json(meAnswer)),
    http.get('/api/v1/venues', () => HttpResponse.json(venuesAnswer)),
    http.get('/api/v1/shows', ({ request }) => {
      const query = new URL(request.url).searchParams
      queries.push(decodeURIComponent(query.toString()))
      return answer(query)
    }),
  )
  return queries
}

// The app of the running test. A request its page still has in flight when the test ends would reach the next test's
// handlers: the city list of one test landed in the next one's count of city-list requests (V1.1 08, found with mount
// and request logs). So each test ends only when its own reads and changes have finished.
let running: ReturnType<typeof createQueryClient> | undefined

afterEach(async () => {
  const client = running
  running = undefined
  if (client) {
    await waitFor(
      () => {
        const open = client.isFetching() + client.isMutating()
        if (open > 0) throw new Error(`${open} requests still in flight at the end of the test`)
      },
      { timeout: 2000 },
    )
  }
})

function renderApp(path: string) {
  const queryClient = createQueryClient()
  running = queryClient
  queryClient.setDefaultOptions({ queries: { retry: false } })
  const router = createAppRouter({
    queryClient,
    history: createMemoryHistory({ initialEntries: [path] }),
  })
  render(<AppRouter router={router} />)
  return router
}

// A page of one Show with this name.
function oneShow(name: string) {
  return HttpResponse.json({
    ...showsAnswer,
    data: [{ ...must(showsAnswer.data[0]), name }],
    total: 1,
  })
}

const searchBox = () => screen.findByRole('searchbox', { name: 'Search shows or performers' })
// The first Show of an answer is named twice: as the featured Show and on its card.
const showName = (name: string) => screen.findAllByRole('heading', { level: 2, name })

beforeEach(() => {
  configureApi()
  fakeClerk.reset()
  fakeClerk.set({ isSignedIn: true })
})

describe('typing in the search box', () => {
  it('asks once, after the typing stops', async () => {
    const queries = serve()
    const router = renderApp('/shows')
    const user = userEvent.setup()
    await screen.findAllByRole('listitem')

    await user.type(await searchBox(), 'raga')

    expect(queries).toHaveLength(1)
    await waitFor(() => expect(queries).toHaveLength(2))
    expect(queries[1]).toBe('text=raga')
    expect(router.state.location.search).toEqual({ text: 'raga' })
  })

  it('never puts an older, slower answer over a newer one', async () => {
    const queries = serve(async (query) => {
      if (query.get('text') === 'slow') {
        await delay(1200)
        return oneShow('The old answer')
      }
      return query.get('text') === 'fast' ? oneShow('The new answer') : oneShow('Every Show')
    })
    renderApp('/shows')
    const user = userEvent.setup()
    await showName('Every Show')

    await user.type(await searchBox(), 'slow')
    await waitFor(() => expect(queries).toContain('text=slow'))
    await user.clear(await searchBox())
    await user.type(await searchBox(), 'fast')
    await showName('The new answer')
    await wait(1300)

    expect(screen.queryAllByRole('heading', { name: 'The old answer' })).toEqual([])
    expect(screen.getAllByRole('heading', { level: 2, name: 'The new answer' })).toHaveLength(2)
  })

  it('under 3 letters applies only the filters and says why', async () => {
    const queries = serve()
    const router = renderApp('/shows?city=Pune')
    const user = userEvent.setup()
    await screen.findAllByRole('listitem')

    await user.type(await searchBox(), 'ar')
    await waitFor(() => expect(router.state.location.search).toEqual({ city: 'Pune', text: 'ar' }))
    await wait(100)

    expect(queries).toEqual(['city=Pune'])
    expect(screen.getByText('Type 3 letters or more to search.')).toBeTruthy()
  })

  it('past 100 characters says so and sends nothing', async () => {
    const queries = serve()
    renderApp('/shows')
    const user = userEvent.setup()
    await screen.findAllByRole('listitem')

    await user.click(await searchBox())
    await user.paste('a'.repeat(101))
    await wait(500)

    expect(screen.getByText('Use 100 characters or fewer.')).toBeTruthy()
    expect((await searchBox()).getAttribute('aria-invalid')).toBe('true')
    expect(queries).toHaveLength(1)
  })
})

describe('the filters in the URL', () => {
  it('a shared link shows the same search, filters and page', async () => {
    const queries = serve()
    renderApp('/shows?text=raga&city=Mumbai&dateFrom=2026-12-01&dateTo=2026-12-31&page=2')
    await screen.findAllByRole('listitem')

    // The page asked for, and the first page of the same search for the featured Show, which may be sent after the list is
    // drawn.
    await waitFor(() =>
      expect(queries.toSorted()).toEqual([
        'page=2&text=raga&city=Mumbai&dateFrom=2026-12-01&dateTo=2026-12-31',
        'text=raga&city=Mumbai&dateFrom=2026-12-01&dateTo=2026-12-31',
      ]),
    )
    expect(((await searchBox()) as HTMLInputElement).value).toBe('raga')
    const chosen = within(screen.getByRole('group', { name: 'City' })).getByRole('button', {
      name: 'Mumbai',
    })
    expect(chosen.getAttribute('aria-pressed')).toBe('true')
    expect((screen.getByLabelText('From') as HTMLInputElement).value).toBe('2026-12-01')
    expect((screen.getByLabelText('To') as HTMLInputElement).value).toBe('2026-12-31')
  })

  it('a bad value falls back to its default', async () => {
    const queries = serve()
    renderApp('/shows?page=0&dateFrom=tomorrow&dateTo=2026-02-30')
    await screen.findAllByRole('listitem')

    expect(queries).toEqual([''])
  })

  it('keeps a search that is a number', async () => {
    const queries = serve()
    renderApp('/shows?text=1975')
    await screen.findAllByRole('listitem')

    expect(queries).toEqual(['text=1975'])
  })

  it('offers each city once, and a new city starts at the first page', async () => {
    const queries = serve()
    const venueQueries: string[] = []
    worker.use(
      http.get('/api/v1/venues', ({ request }) => {
        venueQueries.push(new URL(request.url).searchParams.toString())
        return HttpResponse.json(venuesAnswer)
      }),
    )
    const router = renderApp('/shows?page=2')
    const user = userEvent.setup()
    await screen.findByRole('button', { name: 'Pune' })

    const cities = within(screen.getByRole('group', { name: 'City' })).getAllByRole('button')
    expect(cities.map((chip) => chip.textContent)).toEqual(['All cities', 'Mumbai', 'Pune'])
    // Only cities where something can be booked (20-01).
    expect(venueQueries).toEqual(['pageSize=100&withShows=true'])
    await user.click(screen.getByRole('button', { name: 'Pune' }))

    await waitFor(() => expect(queries).toContain('city=Pune'))
    expect(router.state.location.search).toEqual({ city: 'Pune' })
  })

  it('refuses a range that ends before it starts, without asking', async () => {
    const queries = serve()
    renderApp('/shows?dateFrom=2026-12-10&dateTo=2026-12-01')

    expect(await screen.findByText('The end date is before the start date.')).toBeTruthy()
    await wait(100)
    expect(queries).toEqual([])
  })

  it('moves between numbered pages', async () => {
    const queries = serve(() => HttpResponse.json({ ...showsAnswer, total: 45, totalPages: 3 }))
    const router = renderApp('/shows')
    const user = userEvent.setup()
    await screen.findByText('Page 1 of 3, 45 shows')
    expect(screen.queryByRole('link', { name: 'Previous page' })).toBeNull()

    await user.click(screen.getByRole('link', { name: 'Next page' }))

    await waitFor(() => expect(queries).toContain('page=2'))
    expect(router.state.location.search).toEqual({ page: 2 })
  })

  it('clears every filter from the empty state', async () => {
    const queries = serve((query) =>
      HttpResponse.json(query.get('city') ? noShowsAnswer : showsAnswer),
    )
    const router = renderApp('/shows?city=Pune&text=raga')
    const user = userEvent.setup()
    await screen.findByRole('heading', { level: 2, name: 'No shows match' })

    await user.click(screen.getByRole('button', { name: 'Clear the filters' }))

    expect(await screen.findAllByRole('listitem')).toHaveLength(2)
    expect(router.state.location.search).toEqual({})
    expect(((await searchBox()) as HTMLInputElement).value).toBe('')
    expect(queries.at(-1)).toBe('')
  })
})

describe('the loading skeleton', () => {
  const busy = () => document.querySelector('[data-slot="skeleton"]')

  // Records whether a skeleton was ever on the page, and how long it stayed.
  function watchSkeleton() {
    const seen = { shownAt: 0, goneAt: 0 }
    const observer = new MutationObserver(() => {
      if (busy() && !seen.shownAt) seen.shownAt = performance.now()
      if (!busy() && seen.shownAt && !seen.goneAt) seen.goneAt = performance.now()
    })
    observer.observe(document.body, { childList: true, subtree: true })
    return seen
  }

  it('does not appear for a fast answer', async () => {
    serve()
    const seen = watchSkeleton()
    renderApp('/shows')

    await screen.findAllByRole('listitem')

    expect(seen.shownAt).toBe(0)
  })

  it('stays at least half a second once shown, with the search box in place', async () => {
    serve(async () => {
      await delay(300)
      return HttpResponse.json(showsAnswer)
    })
    const seen = watchSkeleton()
    renderApp('/shows')

    await waitFor(() => expect(busy()).toBeTruthy())
    expect(screen.getByRole('searchbox')).toBeTruthy()
    await screen.findAllByRole('listitem', {}, { timeout: 3000 })
    // The header's links are list items too, so wait for the skeleton itself to go.
    await waitFor(() => expect(seen.goneAt).toBeGreaterThan(0), { timeout: 3000 })

    // The answer came 100 ms after the skeleton; it stayed for its 500 ms all the same.
    expect(seen.goneAt - seen.shownAt).toBeGreaterThanOrEqual(480)
  })
})

describe('too many searches', () => {
  it('shows the wait and keeps the box shut until it is over', async () => {
    let refused = true
    const queries = serve(() =>
      refused
        ? HttpResponse.json(
            {
              code: 'RATE_LIMITED',
              message: 'Too many requests',
              status: 429,
              override: false,
              errors: [],
              action: null,
            },
            { status: 429, headers: { 'Retry-After': '2' } },
          )
        : HttpResponse.json(showsAnswer),
    )
    renderApp('/shows?text=raga')
    const user = userEvent.setup()

    expect(await screen.findByText('Too many tries. Wait 2 seconds.')).toBeTruthy()
    const box = (await searchBox()) as HTMLInputElement
    const again = screen.getByRole('button', { name: 'Try again' }) as HTMLButtonElement
    expect(box.disabled).toBe(true)
    expect(again.disabled).toBe(true)
    refused = false
    await waitFor(() => expect(again.disabled).toBe(false), { timeout: 4000 })
    expect(box.disabled).toBe(false)
    await act(() => user.click(again))

    expect(await screen.findAllByRole('listitem')).toHaveLength(2)
    expect(queries).toEqual(['text=raga', 'text=raga'])
  })
})

describe('a Poster', () => {
  const withPoster = (posterUrl: string) =>
    HttpResponse.json({ ...showsAnswer, data: [{ ...must(showsAnswer.data[0]), posterUrl }] })

  it('has its box size before the picture arrives', async () => {
    // The picture is held back until the checks are done, then let through: a request still open at the end of the file
    // makes MSW's worker.stop() wait for it forever (its worker answers CLIENT_CLOSE only after every open request; V1.1 08).
    let letThrough = () => {}
    const held = new Promise<void>((resolve) => (letThrough = resolve))
    worker.use(
      http.get('/posters/one.webp', async () => {
        await held
        return new HttpResponse(null, { status: 404 })
      }),
    )
    serve(() => withPoster('/posters/one.webp'))
    renderApp('/shows')

    const card = await screen.findByRole('listitem')
    const poster = must(card.querySelector('img'))

    expect(poster.getAttribute('alt')).toBe('')
    expect([poster.getAttribute('width'), poster.getAttribute('height')]).toEqual(['400', '533'])
    const box = must(poster.parentElement).getBoundingClientRect()
    expect(box.height / box.width).toBeCloseTo(4 / 3, 1)
    letThrough()
  })

  it('shows the placeholder when the picture cannot be read', async () => {
    worker.use(http.get('/posters/gone.webp', () => new HttpResponse(null, { status: 503 })))
    serve(() => withPoster('/posters/gone.webp'))
    renderApp('/shows')

    const card = await screen.findByRole('listitem')

    await waitFor(() => expect(card.querySelector('img')).toBeNull())
    expect(card.querySelector('[data-slot="poster-placeholder"]')).toBeTruthy()
  })
})

describe('changes still on their way', () => {
  it('drops a search that was waiting when the person went Back', async () => {
    serve()
    const router = renderApp('/shows?text=first')
    const user = userEvent.setup()
    await screen.findAllByRole('listitem')
    await act(() => router.navigate({ to: '/shows', search: { text: 'second' } }))
    await user.type(await searchBox(), 'x')

    act(() => router.history.back())
    await wait(600)

    expect(router.state.location.search).toEqual({ text: 'first' })
    expect(await searchBox()).toHaveProperty('value', 'first')
  })

  it('does not search for a year that is still being typed', async () => {
    const queries = serve()
    const router = renderApp('/shows')
    const user = userEvent.setup()
    await screen.findAllByRole('listitem')
    const from = screen.getByLabelText('From')

    await user.type(from, '0202-12-01')
    expect(from).toHaveProperty('value', '0202-12-01')
    await wait(100)
    expect(router.state.location.search).toEqual({})

    await user.clear(from)
    await user.type(from, '2026-12-01')
    await waitFor(() => expect(queries.at(-1)).toBe('dateFrom=2026-12-01'))
    expect(queries.join()).not.toContain('0202')
  })

  it('sends nothing again during the wait when the person comes back to the tab', async () => {
    const queries = serve(() =>
      HttpResponse.json(
        {
          code: 'RATE_LIMITED',
          message: 'Too many requests',
          status: 429,
          errors: [],
          override: false,
          action: null,
        },
        { status: 429, headers: { 'Retry-After': '30' } },
      ),
    )
    renderApp('/shows')
    await screen.findByRole('alert')
    const sent = queries.length

    act(() => {
      focusManager.setFocused(false)
      focusManager.setFocused(true)
    })
    await wait(200)

    expect(queries.length).toBe(sent)
    focusManager.setFocused(undefined)
  })
})
