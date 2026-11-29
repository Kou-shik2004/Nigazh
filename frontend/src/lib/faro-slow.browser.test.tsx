import { createMemoryHistory } from '@tanstack/react-router'
import { http, HttpResponse, passthrough } from 'msw'
import { describe, expect, it, vi } from 'vitest'

import { showsBrowseShows } from '@/client/sdk.gen'
import { configureApi } from '@/lib/api'
import { startFaro } from '@/lib/faro'
import { createQueryClient } from '@/lib/query-client'
import { createAppRouter } from '@/router'
import { worker } from '@/test/worker'

// The SDK's chunk never arrives and never fails: a connection that stalls.
vi.mock('@/lib/faro-sdk', async () => {
  await new Promise(() => {})
  return { initialize: () => null }
})

describe('Faro that never arrives', () => {
  it('leaves the API working and the call goes after 2 seconds at most', async () => {
    const reported = vi.fn<(error: unknown) => void>()
    vi.stubGlobal('reportError', reported)
    worker.use(
      http.get('/api/v1/shows', () => HttpResponse.json({ data: [] })),
      // Vitest serves a mocked module over the network; MSW must let that request through.
      http.get(/vitest-mock/, () => passthrough()),
    )
    configureApi()
    const router = createAppRouter({
      queryClient: createQueryClient(),
      history: createMemoryHistory(),
    })

    startFaro(
      {
        VITE_ENVIRONMENT: 'development',
        VITE_CLERK_PUBLISHABLE_KEY: 'pk_test_example-not-a-real-key',
        VITE_TURNSTILE_SITE_KEY: '1x00000000000000000000AA',
        VITE_SITE_URL: 'http://localhost:5173',
        VITE_FARO_URL: 'http://localhost:12347/collect',
      },
      router,
    )
    const started = performance.now()
    const answer = await showsBrowseShows()
    const waited = performance.now() - started

    expect(answer.data).toEqual({ data: [] })
    expect(waited).toBeGreaterThanOrEqual(1900)
    expect(waited).toBeLessThan(4000)
  })
})
