import { useSuspenseQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'

import { ShowError } from '@/components/show-gone'
import { ShowDetails } from '@/features/admin/show-details'
import { TableSkeleton } from '@/features/admin/skeletons'
import { OrphanEdit } from '@/features/organizer-shows/orphan-edit'
import { venueOptions } from '@/features/organizer-shows/queries'
import { adminShowOptions } from '@/lib/admin-show'
import { pageHead } from '@/lib/page-head'
import { showOptions } from '@/lib/show-query'
import { strings } from '@/strings'

export const Route = createFileRoute('/_authed/_admin/admin/shows/$showId')({
  loader: async ({ context, params }) => {
    const { show } = await context.queryClient.ensureQueryData(adminShowOptions(params.showId))
    // The edit form's own reads, only when it will be shown.
    if (show.organizerDeleted && show.status === 'published') {
      await Promise.all([
        context.queryClient.ensureQueryData(showOptions(params.showId)),
        context.queryClient.ensureQueryData(venueOptions()),
      ])
    }
  },
  head: () => pageHead(strings.pages.adminShow),
  pendingComponent: TableSkeleton,
  errorComponent: ShowError,
  component: AdminShowPage,
})

function AdminShowPage() {
  const { showId } = Route.useParams()
  const { data } = useSuspenseQuery(adminShowOptions(showId))
  const { show, etag } = data
  return (
    <div className="flex flex-col gap-xl">
      <ShowDetails key={show.id} show={show} etag={etag} />
      {/* A new form after the queue is turned on: that change made a new version of the Show. */}
      {show.organizerDeleted && show.status === 'published' && (
        <OrphanEdit key={`${showId}-${String(show.queueEnabled)}`} showId={showId} />
      )}
    </div>
  )
}
