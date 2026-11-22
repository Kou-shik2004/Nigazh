import { MutationObserver, type QueryClient, QueryObserver } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { toast } from 'sonner'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { accountsReadMeOptions, organizersApplyMutation } from '@/client/@tanstack/react-query.gen'
import { Toaster } from '@/components/ui/sonner'
import { configureApi } from '@/lib/api'
import { ApiError, type ErrorCode } from '@/lib/errors'
import { createQueryClient } from '@/lib/query-client'
import { worker } from '@/test/worker'

function apiError(code: string, message = 'the text the API sent') {
  return new ApiError({
    status: 409,
    code,
    message,
    errors: [],
    override: false,
    action: null,
    requestId: null,
    retryAfter: null,
  })
}

const toastTexts = () =>
  [...document.querySelectorAll('[data-sonner-toast]')].map((element) => element.textContent)

// Sonner shows a toast a moment after it is called, so "no toast" is only believed after the same wait that a toast
// needs to appear in the tests below.
const settleToasts = () => new Promise((resolve) => setTimeout(resolve, 200))

async function fail(queryClient: QueryClient, error: Error, meta?: { handledCodes?: ErrorCode[] }) {
  await new MutationObserver(queryClient, {
    mutationFn: () => Promise.reject(error),
    meta,
  })
    .mutate()
    .catch(() => undefined)
}

beforeEach(() => {
  configureApi()
  render(<Toaster />)
})

// Toasts live in Sonner's own store, which outlives a test; each one is also a tab stop (docs/notes/frontend.md).
afterEach(async () => {
  toast.dismiss()
  await waitFor(() => {
    if (toastTexts().length > 0) throw new Error('a toast is still shown')
  })
})

describe('the global handler for a failed change', () => {
  it('shows one toast with our text for the code of an unexpected error', async () => {
    await fail(createQueryClient(), apiError('RATE_LIMITED'))

    expect(
      (await screen.findByText('Too many tries. Wait a moment and try again.')).textContent,
    ).toBe('Too many tries. Wait a moment and try again.')
    await settleToasts()
    expect(toastTexts()).toEqual(['Too many tries. Wait a moment and try again.'])
  })

  it('shows no toast for a code the mutation lists as handled', async () => {
    await fail(createQueryClient(), apiError('SHOW_CHANGED'), { handledCodes: ['SHOW_CHANGED'] })

    await settleToasts()
    expect(toastTexts()).toEqual([])
  })

  it('still shows a toast for a code that is not in the list', async () => {
    await fail(createQueryClient(), apiError('RATE_LIMITED'), { handledCodes: ['SHOW_CHANGED'] })

    await screen.findByText('Too many tries. Wait a moment and try again.')
    await settleToasts()
    expect(toastTexts()).toHaveLength(1)
  })

  it('shows the API message for a code of one route that has no text yet', async () => {
    await fail(createQueryClient(), apiError('SHOW_NOT_FOUND', 'This Show does not exist'))

    await screen.findByText('This Show does not exist')
    await settleToasts()
    expect(toastTexts()).toEqual(['This Show does not exist'])
  })

  it('shows the connection text for a request that got no answer', async () => {
    await fail(createQueryClient(), new TypeError('Failed to fetch'))

    await screen.findByText('We could not reach the server. Check your connection and try again.')
    await settleToasts()
    expect(toastTexts()).toHaveLength(1)
  })

  it('shows one toast for a real failed request through the generated mutation', async () => {
    worker.use(
      http.put('/api/v1/organizer/profile', () =>
        HttpResponse.json(
          {
            code: 'INTERNAL_SERVER_ERROR',
            message: 'Something went wrong on our side. Please try again.',
            status: 500,
            override: false,
            errors: [],
          },
          { status: 500 },
        ),
      ),
    )
    await new MutationObserver(createQueryClient(), organizersApplyMutation())
      .mutate({
        body: { organizationName: 'Night Owls', phone: '+91 98765 43210', about: 'Club nights' },
      })
      .catch(() => undefined)

    await screen.findByText('Something went wrong on our side. Please try again.')
    await settleToasts()
    expect(toastTexts()).toHaveLength(1)
  })

  // A read that fails is shown by its own page (the error component, 04-08), never by a toast.
  it('shows no toast for a failed read', async () => {
    worker.use(
      http.get('/api/v1/me', () =>
        HttpResponse.json(
          {
            code: 'FORBIDDEN',
            message: 'You may not do this',
            status: 403,
            override: false,
            errors: [],
          },
          { status: 403 },
        ),
      ),
    )
    const queryClient = createQueryClient()
    await new Promise<void>((resolve) => {
      const observer = new QueryObserver(queryClient, accountsReadMeOptions())
      const unsubscribe = observer.subscribe((result) => {
        if (result.status === 'error') {
          unsubscribe()
          resolve()
        }
      })
    })

    await settleToasts()
    expect(toastTexts()).toEqual([])
  })

  // The meta is typed with the codes that have a text: a code that is not there is a typo, or a code that still needs its
  // text, and either way it must not compile.
  it('does not accept a code that has no text in the list of handled codes', () => {
    const observer = new MutationObserver(createQueryClient(), {
      mutationFn: () => Promise.resolve(),
      // @ts-expect-error NOT_A_CODE is not a code of the API (strings.ts).
      meta: { handledCodes: ['NOT_A_CODE'] },
    })

    // The check is the compiler's: `tsc` fails on this line if the directive above is unused.
    expect(observer).toBeInstanceOf(MutationObserver)
  })
})
