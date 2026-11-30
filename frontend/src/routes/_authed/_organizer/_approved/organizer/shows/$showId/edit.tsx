import { createFileRoute } from '@tanstack/react-router'

import { ShowError } from '@/components/show-gone'
import { EditShow } from '@/features/organizer-shows/edit-show'
import { editShowOptions, venueOptions } from '@/features/organizer-shows/queries'
import { ShowFormSkeleton } from '@/features/organizer-shows/skeletons'
import { pageHead } from '@/lib/page-head'
import { strings } from '@/strings'

export const Route = createFileRoute('/_authed/_organizer/_approved/organizer/shows/$showId/edit')({
  // Read afresh, not from the cache: the form is opened on the latest version.
  loader: ({ context, params }) =>
    Promise.all([
      context.queryClient.fetchQuery(editShowOptions(params.showId)),
      context.queryClient.ensureQueryData(venueOptions()),
    ]),
  head: () => pageHead(strings.pages.editShow),
  pendingComponent: ShowFormSkeleton,
  errorComponent: ShowError,
  component: Edit,
})

function Edit() {
  const { showId } = Route.useParams()
  return (
    <div className="mx-auto flex w-full max-w-prose flex-col gap-xl">
      <h1 className="type-headline-lg">{strings.pages.editShow}</h1>
      <EditShow key={showId} showId={showId} />
    </div>
  )
}
