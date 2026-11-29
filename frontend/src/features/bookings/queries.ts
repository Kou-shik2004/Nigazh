import { infiniteQueryOptions } from '@tanstack/react-query'

import {
  bookingsListBookingsInfiniteQueryKey,
  bookingsReadBookingOptions,
} from '@/client/@tanstack/react-query.gen'
import { bookingsListBookings } from '@/client/sdk.gen'
import type { BookingPeriod } from '@/client/types.gen'

// "My tickets" and one Booking (frontend design 3's freshness table).
export function bookingsOptions(period: BookingPeriod) {
  const query = { period, limit: 20 }
  // Written over the SDK call: the generated infinite options may hold `skipToken`, which a suspense query refuses.
  return infiniteQueryOptions({
    queryKey: bookingsListBookingsInfiniteQueryKey({ query }),
    queryFn: async ({ pageParam, signal }) => {
      const { data } = await bookingsListBookings({
        query: { ...query, cursor: pageParam },
        signal,
        throwOnError: true,
      })
      return data
    },
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.nextCursor,
    staleTime: 30_000,
  })
}

export function bookingOptions(bookingId: string) {
  return { ...bookingsReadBookingOptions({ path: { bookingId } }), staleTime: 30_000 }
}
