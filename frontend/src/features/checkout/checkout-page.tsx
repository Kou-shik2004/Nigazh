import { useSuspenseQuery } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { useEffect, useState } from 'react'

import type { ShowDetail } from '@/client/types.gen'
import { formatRupees } from '@/lib/format'
import { useSecondsLeft } from '@/lib/use-countdown'
import { strings } from '@/strings'

import { LeaveCheckout } from './leave-checkout'
import { Pay } from './pay'
import { reservationOptions } from './queries'
import { Timer } from './timer'

// The Buyer's Reservation (3.7): the Seats and the server's total. The browser adds no prices.
export function CheckoutPage({ show }: { show: ShowDetail }) {
  const { data: reservation } = useSuspenseQuery(reservationOptions(show.id))
  const seconds = useSecondsLeft(Date.parse(reservation.endsAt))
  const navigate = useNavigate()
  // Checkout succeeded: the page is on its way to the confirming page.
  const [sent, setSent] = useState(false)
  // The Reservation's end is the server's clock reaching it: back to the seat map, which says why. A queued Show's
  // Buyer goes back to the queue instead (3.8).
  useEffect(() => {
    if (seconds > 0 || sent) return
    const back = { params: { showId: show.id }, replace: true, ignoreBlocker: true } as const
    void (show.queueEnabled
      ? navigate({ ...back, to: '/shows/$showId/queue', search: { turnEnded: true } })
      : navigate({ ...back, to: '/shows/$showId/seats', search: { timeUp: true } }))
  }, [seconds, sent, navigate, show.id, show.queueEnabled])
  return (
    <div className="flex max-w-prose flex-col gap-lg">
      <header className="flex flex-col gap-xs wrap-break-word">
        <h1 className="type-headline-md">{strings.checkout.heading}</h1>
        <p className="type-body-md">{show.name}</p>
      </header>
      <Timer seconds={seconds} />
      <section
        aria-labelledby="summary-heading"
        className="flex flex-col gap-sm rounded-sm border border-border bg-surface p-lg"
      >
        <h2 id="summary-heading" className="type-headline-sm">
          {strings.checkout.summary}
        </h2>
        <ul className="flex flex-col gap-xs">
          {reservation.seats.map((seat) => (
            <li key={seat.index} className="flex justify-between gap-sm type-body-md">
              <span className="min-w-0 wrap-break-word">
                {strings.checkout.seat(seat.blockName, seat.rowLabel, seat.seatNumber)}
              </span>
              <span>{formatRupees(seat.price)}</span>
            </li>
          ))}
        </ul>
        <p className="flex justify-between gap-sm type-headline-sm">
          <span>{strings.checkout.total}</span>
          <span>{formatRupees(reservation.total)}</span>
        </p>
        <p className="type-body-sm text-muted-foreground">{strings.checkout.includes}</p>
      </section>
      <Pay showId={show.id} onSent={() => setSent(true)} />
      <LeaveCheckout showId={show.id} active={seconds > 0 && !sent} />
    </div>
  )
}
