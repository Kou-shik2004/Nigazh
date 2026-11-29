import { useSuspenseQuery } from '@tanstack/react-query'
import { createFileRoute, redirect } from '@tanstack/react-router'

import { ShowError } from '@/components/show-gone'
import { CheckoutPage } from '@/features/checkout/checkout-page'
import { CheckoutSkeleton } from '@/features/checkout/checkout-skeleton'
import { reservationOptions } from '@/features/checkout/queries'
import { ApiError } from '@/lib/errors'
import { pageHead } from '@/lib/page-head'
import { showOptions } from '@/lib/show-query'
import { strings } from '@/strings'

export const Route = createFileRoute('/_authed/shows/$showId/checkout')({
  loader: async ({ context, params }) => {
    const show = context.queryClient.ensureQueryData(showOptions(params.showId))
    try {
      // `fetchQuery`, not `ensureQueryData`: a Reservation kept from before may have ended or been released.
      await context.queryClient.fetchQuery(reservationOptions(params.showId))
    } catch (error) {
      // With nothing reserved there is nothing to pay: back to the Seats (frontend design 2).
      if (error instanceof ApiError && error.code === 'RESERVATION_NOT_FOUND') {
        throw redirect({ to: '/shows/$showId/seats', params, replace: true })
      }
      throw error
    }
    return show
  },
  head: () => pageHead(strings.checkout.title),
  pendingComponent: CheckoutSkeleton,
  errorComponent: ShowError,
  component: Checkout,
})

function Checkout() {
  const { showId } = Route.useParams()
  const { data } = useSuspenseQuery(showOptions(showId))
  return <CheckoutPage key={showId} show={data} />
}
