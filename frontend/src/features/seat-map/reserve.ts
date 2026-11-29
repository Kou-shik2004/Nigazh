import { useMutation } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'

import { reservationsReserveSeatsMutation } from '@/client/@tanstack/react-query.gen'
import type { ErrorCode } from '@/lib/errors'

import type { SelectionStore } from './selection'

// Said where the action was (frontend design 4), not in a toast.
const handledCodes: ErrorCode[] = [
  'SEAT_TAKEN',
  'NO_SEATS_TOGETHER',
  'BLOCK_NOT_FOUND',
  'TICKET_LIMIT_EXCEEDED',
  'UNPAID_LIMIT_REACHED',
  'BOOKING_PAUSED',
]

// Reserves Seats and goes to checkout (frontend design 5). Never tried again by the client: a repeat is the Buyer's
// choice (frontend design 3).
export function useReserve(showId: string, selection?: SelectionStore) {
  const navigate = useNavigate()
  return useMutation({
    ...reservationsReserveSeatsMutation(),
    meta: { handledCodes },
    onSuccess: (_reservation, { body }) => {
      if (body.seats) selection?.getState().remove(body.seats)
      return navigate({ to: '/shows/$showId/checkout', params: { showId } })
    },
  })
}
