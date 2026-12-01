import { keepPreviousData, skipToken, useQuery } from '@tanstack/react-query'

import { ApiError } from '@/lib/errors'

import { endsBeforeStart, type ShowSearch, showListOptions } from './search'

// The two refusals the page says in place; every other failure is the error page's.
export function refusal(error: unknown): ApiError | null {
  if (!(error instanceof ApiError)) return null
  return error.code === 'RATE_LIMITED' || error.code === 'VALIDATION_FAILED' ? error : null
}

function limitedBy(error: unknown): boolean {
  return refusal(error)?.code === 'RATE_LIMITED'
}

// One hook for the list and the featured Show: both read the same query, so the same rules must hold for both, or
// one of them resends a search the API has just refused.
// `quiet`: a failure never replaces the page (the featured Show only adds to it).
export function useShows(search: ShowSearch, { quiet = false } = {}) {
  const options = showListOptions(search)
  return useQuery({
    ...options,
    // A range the API would refuse is not sent.
    queryFn: endsBeforeStart(search) ? skipToken : options.queryFn,
    // The last answer stays on screen while the next one is on its way.
    placeholderData: keepPreviousData,
    // A refused search is not sent again by itself: coming back to the tab or the network would lift the wait.
    refetchOnWindowFocus: (query) => !limitedBy(query.state.error),
    refetchOnReconnect: (query) => !limitedBy(query.state.error),
    throwOnError: (error, query) => !quiet && query.state.data === undefined && !refusal(error),
  })
}
