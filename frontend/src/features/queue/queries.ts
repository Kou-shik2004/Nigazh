import { queryOptions, skipToken } from '@tanstack/react-query'

export type QueueState = { place: number | null; paused: boolean }

// The one hand-written query key (react.md, Server state): the place comes only from the join's answer and the queue
// stream, so there is no read route and no generated key. Dropped when the page is left, so an old place is never shown.
export function queueStateOptions(showId: string) {
  return queryOptions<QueueState>({
    queryKey: ['queueState', showId],
    queryFn: skipToken,
    staleTime: Infinity,
    gcTime: 0,
  })
}
