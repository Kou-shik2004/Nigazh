import { useSuspenseQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { z } from 'zod'

import { ownShowsOptions } from '@/features/organizer-shows/queries'
import { ShowsTable } from '@/features/organizer-shows/shows-table'
import { ShowsTableSkeleton } from '@/features/organizer-shows/skeletons'
import { pageHead } from '@/lib/page-head'
import { strings } from '@/strings'

// The page number in the URL (frontend design 4, Long lists); anything else falls back to the first page.
const search = z.object({ page: z.int().min(2).max(1_000_000).optional().catch(undefined) })

export const Route = createFileRoute('/_authed/_organizer/_approved/organizer/shows/')({
  head: () => pageHead(strings.pages.organizerShows),
  validateSearch: search,
  loaderDeps: ({ search }) => search,
  loader: ({ context, deps }) => context.queryClient.ensureQueryData(ownShowsOptions(deps.page)),
  pendingComponent: () => (
    <Page>
      <ShowsTableSkeleton />
    </Page>
  ),
  component: OrganizerShows,
})

function Page({ children }: { children: React.ReactNode }) {
  return (
    <section aria-labelledby="organizer-shows-heading" className="flex flex-col gap-xl">
      <h1 id="organizer-shows-heading" className="type-headline-lg">
        {strings.pages.organizerShows}
      </h1>
      {children}
    </section>
  )
}

function OrganizerShows() {
  const { page } = Route.useSearch()
  const { data } = useSuspenseQuery(ownShowsOptions(page))
  return (
    <Page>
      <ShowsTable answer={data} />
    </Page>
  )
}
