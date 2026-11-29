import { useSuspenseQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'

import { ShowError } from '@/components/show-gone'
import { Overview } from '@/features/organizer-shows/overview'
import { ownShowOptions } from '@/features/organizer-shows/queries'
import { OverviewSkeleton } from '@/features/organizer-shows/skeletons'
import { pageHead } from '@/lib/page-head'
import { strings } from '@/strings'

export const Route = createFileRoute('/_authed/_organizer/_approved/organizer/shows/$showId/')({
  loader: ({ context, params }) =>
    context.queryClient.ensureQueryData(ownShowOptions(params.showId)),
  head: ({ loaderData }) => pageHead(loaderData?.name ?? strings.pages.organizerShow),
  pendingComponent: OverviewSkeleton,
  errorComponent: ShowError,
  component: OwnShow,
})

function OwnShow() {
  const { showId } = Route.useParams()
  const { data } = useSuspenseQuery(ownShowOptions(showId))
  return <Overview show={data} />
}
