import { createFileRoute } from '@tanstack/react-router'
import { z } from 'zod'

import { Profiles } from '@/features/admin/profiles'
import { profilesOptions } from '@/features/admin/queries'
import { TableSkeleton } from '@/features/admin/skeletons'
import { pageHead } from '@/lib/page-head'
import { strings } from '@/strings'

// Pending is the page that opens (frontend design 2); the status and the page number are in the URL.
const search = z.object({
  status: z.enum(['approved', 'rejected']).optional().catch(undefined),
  page: z.int().min(2).max(1_000_000).optional().catch(undefined),
})

export const Route = createFileRoute('/_authed/_admin/admin/organizer-profiles')({
  head: () => pageHead(strings.pages.organizerProfiles),
  validateSearch: search,
  loaderDeps: ({ search }) => search,
  loader: ({ context, deps }) =>
    context.queryClient.ensureQueryData(profilesOptions(deps.status ?? 'pending', deps.page)),
  pendingComponent: TableSkeleton,
  component: OrganizerProfiles,
})

function OrganizerProfiles() {
  const { status = 'pending', page } = Route.useSearch()
  return (
    <div className="flex flex-col gap-lg">
      <h1 className="type-headline-lg">{strings.pages.organizerProfiles}</h1>
      <Profiles status={status} page={page} />
    </div>
  )
}
