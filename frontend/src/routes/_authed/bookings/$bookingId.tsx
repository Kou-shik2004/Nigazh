import { createFileRoute } from '@tanstack/react-router'

import { BookingPage } from '@/features/bookings/booking-page'
import { bookingOptions } from '@/features/bookings/queries'
import { BookingSkeleton } from '@/features/bookings/skeletons'
import { pageHead } from '@/lib/page-head'
import { strings } from '@/strings'

export const Route = createFileRoute('/_authed/bookings/$bookingId')({
  loader: ({ context, params }) =>
    context.queryClient.ensureQueryData(bookingOptions(params.bookingId)),
  head: () => pageHead(strings.bookings.booking),
  pendingComponent: BookingSkeleton,
  component: Booking,
})

function Booking() {
  const { bookingId } = Route.useParams()
  return <BookingPage key={bookingId} bookingId={bookingId} />
}
