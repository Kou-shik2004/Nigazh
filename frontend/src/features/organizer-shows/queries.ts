import { queryOptions } from '@tanstack/react-query'

import {
  organizerSalesListBuyersOptions,
  organizerShowsListOwnShowsOptions,
  organizerShowsReadOwnShowOptions,
  organizerShowsReadOwnShowQueryKey,
  venuesListVenuesOptions,
} from '@/client/@tanstack/react-query.gen'
import { organizerShowsReadOwnShow } from '@/client/sdk.gen'

// The Organizer's tables are kept 30 s (frontend design 3, "How fresh each query must be"). The loader and the page
// read through these same options.
export function ownShowsOptions(page: number | undefined) {
  return { ...organizerShowsListOwnShowsOptions({ query: { page } }), staleTime: 30_000 }
}

export function ownShowOptions(showId: string) {
  return { ...organizerShowsReadOwnShowOptions({ path: { showId } }), staleTime: 30_000 }
}

// Every Venue for the Show form's list, 60 s fresh (frontend design 3). One page of 100, as the Show list's city filter.
export function venueOptions() {
  return { ...venuesListVenuesOptions({ query: { pageSize: 100 } }), staleTime: 60_000 }
}

// The Show as the edit form opens it: with its `ETag`, which the save sends back as `If-Match` (low-level 2). Its key is
// the generated one with a mark, so whatever invalidates the Show invalidates this too. Never kept: a form is opened on
// the latest version.
export function editShowOptions(showId: string) {
  const [key] = organizerShowsReadOwnShowQueryKey({ path: { showId } })
  return queryOptions({
    queryKey: [{ ...key, withEtag: true }],
    queryFn: async ({ signal }) => {
      const { data, response } = await organizerShowsReadOwnShow({
        path: { showId },
        signal,
        throwOnError: true,
      })
      return { show: data, etag: response.headers.get('ETag') ?? '' }
    },
    staleTime: 0,
  })
}

// One cursor page of a Show's Buyers (50 at most, the API's default), kept 30 s like the Organizer's other tables.
export function buyersOptions(showId: string, after: string | undefined) {
  return {
    ...organizerSalesListBuyersOptions({ path: { showId }, query: { cursor: after } }),
    staleTime: 30_000,
  }
}
