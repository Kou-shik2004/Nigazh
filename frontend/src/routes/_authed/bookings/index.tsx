import { createFileRoute } from '@tanstack/react-router'
import { z } from 'zod'

import { MyTickets } from '@/features/bookings/my-tickets'
import { bookingsOptions } from '@/features/bookings/queries'
import { BookingSkeleton } from '@/features/bookings/skeletons'
import { pageHead } from '@/lib/page-head'
import { strings } from '@/strings'

export const Route = createFileRoute('/_authed/bookings/')({
  validateSearch: z.object({ period: z.enum(['upcoming', 'past']).optional().catch(undefined) }),
  loaderDeps: ({ search }) => ({ period: search.period ?? 'upcoming' }),
  loader: ({ context, deps }) =>
    context.queryClient.ensureInfiniteQueryData(bookingsOptions(deps.period)),
  head: () => pageHead(strings.bookings.myTickets),
  pendingComponent: BookingSkeleton,
  component: Bookings,
})

function Bookings() {
  const { period } = Route.useSearch()
  return <MyTickets period={period ?? 'upcoming'} />
}
