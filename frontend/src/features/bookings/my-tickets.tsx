import { TicketIcon } from '@phosphor-icons/react/dist/csr/Ticket'
import { useSuspenseInfiniteQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'

import type { BookingPeriod } from '@/client/types.gen'
import { FormError } from '@/components/form-error'
import { Button, buttonVariants } from '@/components/ui/button'
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from '@/components/ui/empty'
import { Spinner } from '@/components/ui/spinner'
import { errorText } from '@/lib/errors'
import { formatShowTime } from '@/lib/format'
import { strings } from '@/strings'

import { bookingsOptions } from './queries'
import { TicketFrame } from './ticket-frame'

const text = strings.bookings
const periods: BookingPeriod[] = ['upcoming', 'past']

// The Buyer's Bookings, upcoming or past (frontend design 2 and 4): "Load more" adds the next page below.
export function MyTickets({ period }: { period: BookingPeriod }) {
  const list = useSuspenseInfiniteQuery(bookingsOptions(period))
  const bookings = list.data.pages.flatMap((page) => page.data)
  return (
    <div className="mx-auto flex w-full max-w-prose flex-col gap-lg">
      <h1 className="type-headline-lg">{text.myTickets}</h1>
      <nav aria-label={text.periods} className="flex gap-sm">
        {periods.map((each) => (
          <Link
            key={each}
            to="/bookings"
            search={{ period: each }}
            replace
            aria-current={each === period ? 'page' : undefined}
            className={buttonVariants({ variant: each === period ? 'primary' : 'secondary' })}
          >
            {text.period[each]}
          </Link>
        ))}
      </nav>
      {bookings.length === 0 ? (
        <Empty>
          <EmptyHeader>
            <EmptyMedia>
              <TicketIcon />
            </EmptyMedia>
            <EmptyTitle level={2}>{text.none}</EmptyTitle>
            <EmptyDescription>{text.noneText}</EmptyDescription>
          </EmptyHeader>
          <EmptyContent>
            <Link to="/shows" className={buttonVariants()}>
              {text.findShow}
            </Link>
          </EmptyContent>
        </Empty>
      ) : (
        <ul className="flex flex-col gap-md">
          {bookings.map((booking) => (
            <li key={booking.id}>
              <Link
                to="/bookings/$bookingId"
                params={{ bookingId: booking.id }}
                className="group block rounded-lg transition-all hover:-translate-y-0.5 hover:shadow-lift"
              >
                <TicketFrame
                  showId={booking.show.id}
                  stub={
                    <>
                      <span className="type-label-md">{booking.code}</span>
                      <span className="type-body-sm text-muted-foreground">
                        {text.count(booking.ticketCount)}
                        {booking.status !== 'confirmed' && ` · ${text.status[booking.status]}`}
                      </span>
                    </>
                  }
                >
                  <span className="type-headline-sm group-hover:text-primary">
                    {booking.show.name}
                  </span>
                  <span className="type-label-md">{formatShowTime(booking.show.startsAt)}</span>
                  <span className="type-body-sm text-muted-foreground">
                    {booking.show.venue.name}, {booking.show.venue.city}
                  </span>
                </TicketFrame>
              </Link>
            </li>
          ))}
        </ul>
      )}
      <FormError message={list.isFetchNextPageError ? errorText(list.error) : undefined} />
      {list.hasNextPage && (
        <Button
          variant="secondary"
          disabled={list.isFetchingNextPage}
          focusableWhenDisabled
          aria-busy={list.isFetchingNextPage}
          onClick={() => void list.fetchNextPage()}
        >
          {list.isFetchingNextPage && <Spinner />}
          {text.loadMore}
        </Button>
      )}
    </div>
  )
}
