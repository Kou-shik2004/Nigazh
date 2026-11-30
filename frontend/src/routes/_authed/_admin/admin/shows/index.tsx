import { createFileRoute } from '@tanstack/react-router'
import { z } from 'zod'

import { showsOptions } from '@/features/admin/queries'
import { AllShows } from '@/features/admin/shows-table'
import { TableSkeleton } from '@/features/admin/skeletons'
import { pageHead } from '@/lib/page-head'
import { strings } from '@/strings'

const search = z.object({ page: z.int().min(2).max(1_000_000).optional().catch(undefined) })

export const Route = createFileRoute('/_authed/_admin/admin/shows/')({
  head: () => pageHead(strings.pages.adminShows),
  validateSearch: search,
  loaderDeps: ({ search }) => search,
  loader: ({ context, deps }) => context.queryClient.ensureQueryData(showsOptions(deps.page)),
  pendingComponent: TableSkeleton,
  component: AdminShows,
})

function AdminShows() {
  const { page } = Route.useSearch()
  return (
    <div className="flex flex-col gap-lg">
      <h1 className="type-headline-lg">{strings.pages.adminShows}</h1>
      <AllShows page={page} />
    </div>
  )
}
