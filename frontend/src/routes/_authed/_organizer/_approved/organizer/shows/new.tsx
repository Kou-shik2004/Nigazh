import { createFileRoute } from '@tanstack/react-router'

import { CreateShow } from '@/features/organizer-shows/create-show'
import { venueOptions } from '@/features/organizer-shows/queries'
import { ShowFormSkeleton } from '@/features/organizer-shows/skeletons'
import { pageHead } from '@/lib/page-head'
import { strings } from '@/strings'

export const Route = createFileRoute('/_authed/_organizer/_approved/organizer/shows/new')({
  loader: ({ context }) => context.queryClient.ensureQueryData(venueOptions()),
  head: () => pageHead(strings.pages.newShow),
  pendingComponent: ShowFormSkeleton,
  component: NewShow,
})

function NewShow() {
  return (
    <div className="flex flex-col gap-xl">
      <h1 className="type-display-sm">{strings.pages.newShow}</h1>
      <CreateShow />
    </div>
  )
}
