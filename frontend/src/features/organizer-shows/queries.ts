import {
  organizerShowsListOwnShowsOptions,
  organizerShowsReadOwnShowOptions,
  venuesListVenuesOptions,
} from '@/client/@tanstack/react-query.gen'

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
