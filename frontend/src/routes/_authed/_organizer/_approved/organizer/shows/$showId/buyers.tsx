import { createFileRoute, redirect } from '@tanstack/react-router'
import { z } from 'zod'

import { ShowError } from '@/components/show-gone'
import { Buyers } from '@/features/organizer-shows/buyers'
import { buyersOptions } from '@/features/organizer-shows/queries'
import { BuyersSkeleton } from '@/features/organizer-shows/skeletons'
import { ApiError } from '@/lib/errors'
import { pageHead } from '@/lib/page-head'
import { strings } from '@/strings'

export const Route = createFileRoute(
  '/_authed/_organizer/_approved/organizer/shows/$showId/buyers',
)({
  validateSearch: z.object({ after: z.string().optional().catch(undefined) }),
  loaderDeps: ({ search }) => ({ after: search.after }),
  loader: async ({ context, params, deps }) => {
    try {
      await context.queryClient.ensureQueryData(buyersOptions(params.showId, deps.after))
    } catch (error) {
      // A cursor the API refuses shows the first page, not an error (3.17).
      if (deps.after && error instanceof ApiError && error.errors.some((e) => e.field === 'cursor'))
        throw redirect({
          to: '/organizer/shows/$showId/buyers',
          params,
          search: {},
          replace: true,
        })
      throw error
    }
  },
  head: () => pageHead(strings.pages.buyers),
  pendingComponent: BuyersSkeleton,
  errorComponent: ShowError,
  component: BuyerList,
})

function BuyerList() {
  const { showId } = Route.useParams()
  const { after } = Route.useSearch()
  return (
    <div className="flex flex-col gap-xl">
      <h1 className="type-headline-lg">{strings.pages.buyers}</h1>
      <Buyers showId={showId} after={after} />
    </div>
  )
}
