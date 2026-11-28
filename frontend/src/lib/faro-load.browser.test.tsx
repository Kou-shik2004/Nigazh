import { createMemoryHistory } from '@tanstack/react-router'
import { http, HttpResponse } from 'msw'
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
  it('leaves the API working and reports why', async () => {
    const reported = vi.fn<(error: unknown) => void>()
    vi.stubGlobal('reportError', reported)
    worker.use(http.get('/api/v1/shows', () => HttpResponse.json({ data: [] })))
    configureApi()
    const router = createAppRouter({
      queryClient: createQueryClient(),
      history: createMemoryHistory(),
    })

    startFaro(
      {
        VITE_ENVIRONMENT: 'development',
        VITE_CLERK_PUBLISHABLE_KEY: 'pk_test_example-not-a-real-key',
        VITE_SITE_URL: 'http://localhost:5173',
        VITE_FARO_URL: 'http://localhost:12347/collect',
      },
      router,
    )
    const answer = await showsBrowseShows()

    expect(answer.data).toEqual({ data: [] })
    expect(reported).toHaveBeenCalledTimes(1)
  })
})
