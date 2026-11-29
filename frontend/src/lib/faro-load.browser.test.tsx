import { createMemoryHistory } from '@tanstack/react-router'
import { http, HttpResponse, passthrough } from 'msw'
import { describe, expect, it, vi } from 'vitest'

import { showsBrowseShows } from '@/client/sdk.gen'
import { configureApi } from '@/lib/api'
import { startFaro } from '@/lib/faro'
import { createQueryClient } from '@/lib/query-client'
import { createAppRouter } from '@/router'
import { worker } from '@/test/worker'

// The SDK's chunk cannot be loaded: a blocker, or a connection that dropped.
vi.mock('@/lib/faro-sdk', () => {
  throw new Error('the chunk is gone')
})

describe('Faro that cannot load', () => {
  it('leaves the API working and is not reported as a bug of ours', async () => {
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
    const answer = await showsBrowseShows()

    expect(answer.data).toEqual({ data: [] })
    // A blocker or a dropped connection: Sentry gets only bugs (frontend design 7, E8).
    expect(reported).not.toHaveBeenCalled()
  })
})
