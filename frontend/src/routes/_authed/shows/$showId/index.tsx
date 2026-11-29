import { useSuspenseQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'

import { showsReadShowOptions } from '@/client/@tanstack/react-query.gen'
import { ShowError } from '@/components/show-gone'
import { ShowPage, ShowPageSkeleton } from '@/features/show-page/show-detail'
import { pageHead } from '@/lib/page-head'
import { strings } from '@/strings'

// Kept a minute (frontend design 3, "How fresh each query must be"). The loader and the page read it through these
// same options.
function showOptions(showId: string) {
  return { ...showsReadShowOptions({ path: { showId } }), staleTime: 60_000 }
}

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
