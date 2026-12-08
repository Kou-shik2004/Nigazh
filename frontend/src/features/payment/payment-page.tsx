import { useQueryClient, useSuspenseQuery } from '@tanstack/react-query'
import { Link, Navigate } from '@tanstack/react-router'
import { useEffect } from 'react'

import { bookingsListBookingsInfiniteQueryKey } from '@/client/@tanstack/react-query.gen'
import type { FailureReason } from '@/client/types.gen'
import { buttonVariants } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'
import { strings } from '@/strings'

import { paymentOptions } from './queries'

const text = strings.payment

function failureText(reason: FailureReason | null): string {
  switch (reason) {
    case 'payment_failed':
      return text.notThrough
    // The money was taken and the Seats could not be booked: it goes back by itself (3.7).
    case 'amount_mismatch':
    case 'order_mismatch':
    case 'currency_mismatch':
    case 'show_cancelled':
    case 'reservation_gone':
    case 'seat_taken':
    case null:
      return text.notBooked
  }
}

// "Confirming your payment…": while the first read loads (the route's loading screen) and until the server has settled
// the payment (frontend design 4).
export function Confirming() {
  return (
    <output className="stage-glow flex flex-col items-center gap-lg py-3xl type-headline-md">
      <Spinner />
      {text.confirming}
    </output>
  )
}

export function PaymentPage({ paymentId }: { paymentId: string }) {
  const { data } = useSuspenseQuery(paymentOptions(paymentId))
  const queryClient = useQueryClient()
  // A new Booking: a list of them read in the last 30 s does not hold it.
  useEffect(() => {
    if (!data.bookingId) return
    void queryClient.invalidateQueries({ queryKey: bookingsListBookingsInfiniteQueryKey() })
  }, [data.bookingId, queryClient])
  // With a Booking, also one being refunded or refunded since: its page says so.
  if (data.bookingId && data.status !== 'created' && data.status !== 'failed') {
    return (
      <Navigate
        to="/bookings/$bookingId"
        params={{ bookingId: data.bookingId }}
        search={{ paid: data.status === 'paid' || undefined }}
        replace
      />
    )
  }
  if (data.status === 'created') return <Confirming />
  return (
    <div className="mx-auto flex max-w-prose flex-col items-center gap-lg py-xl text-center">
      <h1 className="type-headline-md">{text.failed}</h1>
      <p role="alert" className="type-body-md">
        {failureText(data.failureReason)}
      </p>
      <Link to="/shows" className={buttonVariants({ variant: 'secondary' })}>
        {strings.showGone.action}
      </Link>
    </div>
  )
}
