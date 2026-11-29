import { useSuspenseQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'

import { buttonVariants } from '@/components/ui/button'
import { formatShowTime } from '@/lib/format'
import { strings } from '@/strings'

import { BookingActions } from './booking-actions'
import { bookingOptions } from './queries'
import { TicketDownload } from './ticket-download'

const text = strings.bookings

// One Booking: the confirmation page after a payment (frontend design 8), so everything comes from the address.
export function BookingPage({ bookingId }: { bookingId: string }) {
  const { data: booking } = useSuspenseQuery(bookingOptions(bookingId))
  const { show } = booking
  const invalid = booking.status === 'refunded' ? text.status.refunded : text.status.cancelled
  return (
    <div className="flex max-w-prose flex-col gap-lg wrap-break-word">
      <header className="flex flex-col gap-xs">
        <h1 className="type-headline-md">{show.name}</h1>
        <p className="type-body-md">{show.performer}</p>
        <p className="type-body-md">
          {formatShowTime(show.startsAt)} · {show.venue.name}, {show.venue.city}
        </p>
        <p className="type-label-lg">{text.code(booking.code)}</p>
      </header>
      {booking.status !== 'confirmed' && (
        <output className="block rounded-sm bg-surface-raised p-lg">
          {text.status[booking.status]}
        </output>
      )}
      {booking.refundStatus !== 'none' && (
        <p className="type-body-md">{text.refund[booking.refundStatus]}</p>
      )}
      {booking.refundRequestEndsAt &&
        booking.status === 'confirmed' &&
        show.status !== 'cancelled' && (
          <p className="type-body-md">
            {text.lastRefundDay(formatShowTime(booking.refundRequestEndsAt))}
          </p>
        )}
      <ul className="flex flex-col gap-md">
        {booking.tickets.map((ticket) => {
          const name = `${ticket.row}${ticket.seat}`
          return (
            <li
              key={ticket.id}
              className="flex flex-wrap items-center justify-between gap-sm rounded-sm border border-border bg-surface p-lg"
            >
              <span className="type-body-md">
                {text.ticket(ticket.block, ticket.row, ticket.seat)}
              </span>
              {ticket.valid ? (
                <TicketDownload ticketId={ticket.id} name={`${booking.code}-${name}`} />
              ) : (
                <span className="type-label-lg text-muted-foreground">{invalid}</span>
              )}
            </li>
          )
        })}
      </ul>
      <BookingActions booking={booking} />
      <Link to="/bookings" className={buttonVariants({ variant: 'link' })}>
        {text.myTickets}
      </Link>
    </div>
  )
}
