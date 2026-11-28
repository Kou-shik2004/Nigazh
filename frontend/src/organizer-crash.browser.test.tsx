import { createMemoryHistory } from '@tanstack/react-router'
import { render, screen } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, it, vi } from 'vitest'

import { AppRouter } from '@/components/app-router'
import { configureApi } from '@/lib/api'
import { createQueryClient } from '@/lib/query-client'
import { createAppRouter } from '@/router'
import { strings } from '@/strings'
import { meAnswer } from '@/test/answers'
import { fakeClerk } from '@/test/fake-clerk'
import { worker } from '@/test/worker'

vi.mock('@clerk/react', async () => (await import('@/test/fake-clerk')).fakeClerkModule)
it('shows the error page inside the frame when an Organizer page crashes', async () => {
  // A bug inside an Organizer page: reading one of its texts throws while it renders.
  Object.defineProperty(strings.organizerApply, 'intro', {
    get: () => {
      throw new Error('a bug in the apply page')
    },
  })
  configureApi()
  fakeClerk.reset()
  fakeClerk.set({ isSignedIn: true })
  worker.use(http.get('/api/v1/me', () => HttpResponse.json(meAnswer)))
  const router = createAppRouter({
    queryClient: createQueryClient(),
    history: createMemoryHistory({ initialEntries: ['/organizer/apply'] }),
  })
  render(<AppRouter router={router} />)

  expect(
    await screen.findByRole('heading', { level: 1, name: 'Something went wrong on our side' }),
  ).toBeTruthy()
  expect(screen.getByRole('link', { name: 'Rowlight' })).toBeTruthy()
  expect(screen.getByRole('button', { name: 'Sign out' })).toBeTruthy()
})
