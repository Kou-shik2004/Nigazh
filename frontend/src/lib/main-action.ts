import type { ShowDetail } from '@/client/types.gen'

// The one main action of a Show page, from the Show's state and the server's clock (frontend design 2). A convenience
// only: the server refuses anything too early or too late.
const QUEUE_OPENS_BEFORE_MS = 30 * 60 * 1000

type Timing = Pick<
  ShowDetail,
  'status' | 'queueEnabled' | 'bookingOpensAt' | 'bookingClosesAt' | 'startsAt'
>

export type MainAction =
  | { kind: 'cancelled' }
  | { kind: 'joinQueue' | 'pickSeats' | 'closed' }
  // Not yet: `until` is the moment (milliseconds) the action changes.
  | { kind: 'opensLater' | 'queueOpensLater'; until: number }

export function mainAction(show: Timing, now: number): MainAction {
  if (show.status === 'cancelled') return { kind: 'cancelled' }
  if (now >= Date.parse(show.bookingClosesAt) || now >= Date.parse(show.startsAt)) {
    return { kind: 'closed' }
  }
  const opens = Date.parse(show.bookingOpensAt)
  if (show.queueEnabled) {
    const queueOpens = opens - QUEUE_OPENS_BEFORE_MS
    return now >= queueOpens
      ? { kind: 'joinQueue' }
      : { kind: 'queueOpensLater', until: queueOpens }
  }
  return now >= opens ? { kind: 'pickSeats' } : { kind: 'opensLater', until: opens }
}
