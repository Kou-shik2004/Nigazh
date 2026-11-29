import { reservationsReadReservationOptions } from '@/client/@tanstack/react-query.gen'

// The Buyer's Reservation of a Show (frontend design 3): never fresh, its end time drives the timer.
export function reservationOptions(showId: string) {
  return { ...reservationsReadReservationOptions({ path: { showId } }), staleTime: 0 }
}
