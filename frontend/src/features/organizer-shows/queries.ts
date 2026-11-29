import {
  organizerShowsListOwnShowsOptions,
  organizerShowsReadOwnShowOptions,
} from '@/client/@tanstack/react-query.gen'

// The Organizer's tables are kept 30 s (frontend design 3, "How fresh each query must be"). The loader and the page
// read through these same options.
export function ownShowsOptions(page: number | undefined) {
  return { ...organizerShowsListOwnShowsOptions({ query: { page } }), staleTime: 30_000 }
}

export function ownShowOptions(showId: string) {
  return { ...organizerShowsReadOwnShowOptions({ path: { showId } }), staleTime: 30_000 }
}
