import { useSuspenseQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'

import { ShowError } from '@/components/show-gone'
import { ShowPage } from '@/features/show-page/show-detail'
import { ShowPageSkeleton } from '@/features/show-page/show-page-skeleton'
import { pageHead } from '@/lib/page-head'
import { showOptions } from '@/lib/show-query'
import { strings } from '@/strings'

export const Route = createFileRoute('/_authed/shows/$showId/')({
  loader: ({ context, params }) => context.queryClient.ensureQueryData(showOptions(params.showId)),
  head: ({ loaderData }) => pageHead(loaderData?.name ?? strings.pages.show),
  pendingComponent: ShowPageSkeleton,
  errorComponent: ShowError,
  component: Show,
})

function Show() {
  const { showId } = Route.useParams()
  const { data } = useSuspenseQuery(showOptions(showId))
  return <ShowPage show={data} />
}
