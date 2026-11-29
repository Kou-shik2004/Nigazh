import { useSuspenseQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useState } from 'react'
import { z } from 'zod'

import { ShowError } from '@/components/show-gone'
import { QueuePage } from '@/features/queue/queue-page'
import { QueueSkeleton } from '@/features/queue/queue-skeleton'
import { pageHead } from '@/lib/page-head'
import { showOptions } from '@/lib/show-query'
import { strings } from '@/strings'

export const Route = createFileRoute('/_authed/shows/$showId/queue')({
  // `turnEnded` is set by the page that ran out of time: the seat map or checkout.
  validateSearch: z.object({ turnEnded: z.boolean().optional().catch(undefined) }),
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
  const search = Route.useSearch()
  const navigate = Route.useNavigate()
  // Said once: kept for this visit, and taken out of the address.
  const [turnEnded] = useState(search.turnEnded ?? false)
  useEffect(() => {
    if (search.turnEnded === undefined) return
    void navigate({ search: {}, replace: true })
  }, [search.turnEnded, navigate])
  return <QueuePage key={showId} show={data} turnEnded={turnEnded} />
}
