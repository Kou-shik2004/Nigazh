import { CheckCircleIcon } from '@phosphor-icons/react/dist/csr/CheckCircle'
import { useSuspenseQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'

import { buttonVariants } from '@/components/ui/button'
import { formatShowTime } from '@/lib/format'
import { useServerNow } from '@/lib/use-countdown'
import { strings } from '@/strings'

import { BookingActions } from './booking-actions'
import { bookingOptions } from './queries'
import { TicketDownload } from './ticket-download'
import { TicketFrame } from './ticket-frame'

const text = strings.bookings

// One Booking: the confirmation page after a payment (frontend design 8), so everything comes from the address.
// `paid` is set by the confirming page, for the moment of success.
export function BookingPage({ bookingId, paid }: { bookingId: string; paid: boolean }) {
  const { data: booking } = useSuspenseQuery(bookingOptions(bookingId))
  const { show } = booking
  const now = useServerNow()
  const invalid = booking.status === 'refunded' ? text.status.refunded : text.status.cancelled
  return (
    <div className="mx-auto flex max-w-prose flex-col gap-lg wrap-break-word">
      {paid && booking.status === 'confirmed' && (
        <output className="stage-glow -mt-xl flex flex-col items-center gap-sm pt-3xl pb-xl text-center">
          <CheckCircleIcon
            weight="fill"
            aria-hidden="true"
            className="size-14 animate-in text-primary duration-500 zoom-in-50 fade-in-0"
          />
          <span className="type-headline-lg">{text.successTitle}</span>
          <span className="type-body-md text-muted-foreground">{text.successText}</span>
        </output>
      )}
      <TicketFrame
        showId={show.id}
        stub={
          <>
            <span className="type-body-sm text-muted-foreground">{text.codeName}</span>
            <span className="type-label-md">{booking.code}</span>
          </>
        }
      >
        <h1 className="type-headline-md">{show.name}</h1>
        <p className="type-body-md">{show.performer}</p>
        <p className="type-label-md">{formatShowTime(show.startsAt)}</p>
        <p className="type-body-sm text-muted-foreground">
          {show.venue.name}, {show.venue.city}
        </p>
      </TicketFrame>
      {booking.status !== 'confirmed' && (
        <output className="block rounded-md bg-surface-raised p-lg">
          {text.status[booking.status]}
        </output>
      )}
      {booking.refundStatus !== 'none' && (
        <p className="type-body-md">{text.refund[booking.refundStatus]}</p>
      )}
      {booking.refundRequestEndsAt &&
        booking.status === 'confirmed' &&
        booking.refundStatus === 'none' &&
        show.status !== 'cancelled' &&
        Date.parse(booking.refundRequestEndsAt) > now && (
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
              className="flex flex-wrap items-center justify-between gap-sm rounded-md border border-border bg-surface p-lg"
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
