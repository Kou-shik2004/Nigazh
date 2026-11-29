import { queryOptions } from '@tanstack/react-query'

import { reservationsReadSeatMapQueryKey } from '@/client/@tanstack/react-query.gen'
import { reservationsReadSeatMap } from '@/client/sdk.gen'

import { toSeatStates } from './seat-state'

// The seat map read, kept in the cache as bytes (frontend design 5). Never fresh and never read again on focus: the
// stream and full re-reads keep it current (frontend design 3, `seat-map-feed.ts`).
export function seatMapOptions(showId: string, seatCount: number) {
  const path = { showId }
  return queryOptions({
    queryKey: reservationsReadSeatMapQueryKey({ path }),
    queryFn: async ({ signal }) => {
      const { data } = await reservationsReadSeatMap({ path, signal, throwOnError: true })
      return toSeatStates(data, seatCount)
    },
    staleTime: 0,
    refetchOnWindowFocus: false,
  })
}
