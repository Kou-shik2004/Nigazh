import { MutationCache, QueryClient } from '@tanstack/react-query'

import { ApiError, type ErrorCode, errorText } from '@/lib/errors'
import { fullPageFailureOf } from '@/lib/failure'
import { showFullPage } from '@/lib/page-state'
import { toastError } from '@/lib/toast'

// Every error is an `ApiError`, or the plain `TypeError` of a request that got no answer (frontend design 3, E3). A
// mutation names the codes its page shows in place, so the global handler does not show them a second time. Only codes
// that have a text can be named: a typo does not compile.
declare module '@tanstack/react-query' {
  interface Register {
    defaultError: ApiError | Error
    mutationMeta: { handledCodes?: ErrorCode[] }
  }
}

// Frontend design 3, E3: a read is tried again twice, so three tries in all, and never after a 4xx: the same request
// would get the same refusal. Nor after `WAKING_UP`: the database takes minutes to wake, and the waking page checks
// again by itself. `failureCount` is the library's count: 0 when the first try has failed.
export function shouldRetryRead(failureCount: number, error: Error): boolean {
  const refused = error instanceof ApiError && error.status >= 400 && error.status < 500
  const waking = error instanceof ApiError && error.code === 'WAKING_UP'
  return !refused && !waking && failureCount < 2
}

export function createQueryClient(): QueryClient {
  return new QueryClient({
    // One toast for an error nobody expected (react.md, Server state). A read never comes here: its page shows it.
    mutationCache: new MutationCache({
      onError: (error, _variables, _onMutateResult, mutation) => {
        const handled =
          error instanceof ApiError &&
          mutation.meta?.handledCodes?.some((code) => code === error.code)
        if (handled) return
        // The site is paused, sign-in is down or the account is suspended: no toast tells that, the whole page does
        // (E3; a suspended account is never signed out).
        const fullPage = fullPageFailureOf(error)
        if (fullPage) showFullPage(fullPage)
        else toastError(errorText(error))
      },
    }),
    defaultOptions: {
      queries: {
        retry: shouldRetryRead,
        // Every query states its own freshness (frontend design 3's table). This is for one that does not: the
        // shortest non-zero time of that table, so it is never older than the table allows.
        staleTime: 30_000,
      },
      // A change is never tried again (the library's default, `retry: 0`): a repeated reserve or pay must be the
      // person's decision (frontend design 3, E3).
    },
  })
}

// The one client of the app (react.md, Server state). `createQueryClient` stays a function for the tests, which each
// need an empty cache of their own; the app makes this one, once.
export const queryClient = createQueryClient()
