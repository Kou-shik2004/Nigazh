import { QueryClient } from '@tanstack/react-query'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { configureApi } from '@/lib/api'
import { meOptions } from '@/lib/me'
import { meAnswer } from '@/test/answers'
import { worker } from '@/test/worker'

// Frontend design 3, "How fresh each query must be": `GET /me` is read once and kept until sign-out (which empties the
// cache) or a profile change (which invalidates it). A page that reads it with `useQuery` must not read it again later.
describe('meOptions', () => {
  beforeEach(() => configureApi())
  afterEach(() => vi.useRealTimers())

  function countMeCalls() {
    const calls: string[] = []
    worker.use(
      http.get('/api/v1/me', ({ request }) => {
        calls.push(request.url)
        return HttpResponse.json(meAnswer)
      }),
    )
    return calls
  }

  it.each([
    ['an hour', 3_600_000],
    ['a day', 86_400_000],
  ])(
    'is still fresh after %s, so a page reading it later makes no second call',
    async (_name, later) => {
      vi.useFakeTimers({ toFake: ['Date'] })
      const calls = countMeCalls()
      const queryClient = new QueryClient()

      await queryClient.fetchQuery(meOptions())
      vi.setSystemTime(Date.now() + later)
      await queryClient.fetchQuery(meOptions())

      expect(calls).toHaveLength(1)
    },
  )

  it('is read again after the cache is emptied by a sign-out', async () => {
    const calls = countMeCalls()
    const queryClient = new QueryClient()

    await queryClient.fetchQuery(meOptions())
    queryClient.clear()
    await queryClient.fetchQuery(meOptions())

    expect(calls).toHaveLength(2)
  })

  it('is read again after a profile change invalidates it', async () => {
    const calls = countMeCalls()
    const queryClient = new QueryClient()

    await queryClient.fetchQuery(meOptions())
    await queryClient.invalidateQueries({ queryKey: meOptions().queryKey })
    await queryClient.fetchQuery(meOptions())

    expect(calls).toHaveLength(2)
  })
})
