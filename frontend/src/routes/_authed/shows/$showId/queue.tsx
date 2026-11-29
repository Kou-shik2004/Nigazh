import { useSuspenseQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'

import { ShowError } from '@/components/show-gone'
import { QueuePage } from '@/features/queue/queue-page'
import { QueueSkeleton } from '@/features/queue/queue-skeleton'
import { pageHead } from '@/lib/page-head'
import { showOptions } from '@/lib/show-query'
import { strings } from '@/strings'

export const Route = createFileRoute('/_authed/shows/$showId/queue')({
  loader: ({ context, params }) => context.queryClient.ensureQueryData(showOptions(params.showId)),
  head: ({ loaderData }) =>
    pageHead(loaderData ? strings.queue.title(loaderData.name) : strings.pages.show),
  pendingComponent: QueueSkeleton,
  errorComponent: ShowError,
  component: Queue,
})

function Queue() {
  const { showId } = Route.useParams()
  const { data } = useSuspenseQuery(showOptions(showId))
  return <QueuePage key={showId} show={data} />
}
