import { useMutation } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'

import { reservationsReserveSeatsMutation } from '@/client/@tanstack/react-query.gen'
import { ApiError, type ErrorCode } from '@/lib/errors'
import { removePass } from '@/lib/queue-pass'

import type { SelectionStore } from './selection'

// Said where the action was (frontend design 4), not in a toast.
export const handledCodes: ErrorCode[] = [
  'SEAT_TAKEN',
  'NO_SEATS_TOGETHER',
  'BLOCK_NOT_FOUND',
  'TICKET_LIMIT_EXCEEDED',
  'UNPAID_LIMIT_REACHED',
  'BOOKING_PAUSED',
  'QUEUE_PASS_REQUIRED',
  'CAPTCHA_REQUIRED',
  'CAPTCHA_FAILED',
]

// Reserves Seats (frontend design 5). Never tried again by the client: a repeat is the Buyer's
// choice (frontend design 3).
export function useReserve(selection?: SelectionStore) {
  return useMutation({
    ...reservationsReserveSeatsMutation(),
    meta: { handledCodes },
    onMutate: ({ body }) => selection?.getState().setSending(body.seats ?? []),
    // Before the page's own callbacks, so a refused reserve's next read drops what someone else took.
    onSettled: () => selection?.getState().setSending([]),
    onSuccess: (_reservation, { body, path }) => {
      // The pass allows one Reservation (3.8).
      removePass(path.showId)
      if (body.seats) selection?.getState().remove(body.seats)
    },
  })
}

// Passed to `mutate`, not to the hook: it does not run once the Buyer has left the seat map.
export function useToCheckout(showId: string) {
  const navigate = useNavigate()
  return () => void navigate({ to: '/shows/$showId/checkout', params: { showId } })
}

// A reserve refused for want of a pass (the turn ended: checkout left, an old tab, a typed address) sends the Buyer to
// the queue page, where they join again (3.8), the same move as `PassEnd`. Passed to `mutate`, like `useToCheckout`.
export function useToQueue(showId: string) {
  const navigate = useNavigate()
  return (error: unknown) => {
    if (!(error instanceof ApiError) || error.code !== 'QUEUE_PASS_REQUIRED') return
    removePass(showId)
    void navigate({
      to: '/shows/$showId/queue',
      params: { showId },
      search: { turnEnded: true },
      replace: true,
    })
  }
}
