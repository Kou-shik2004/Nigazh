import { useSuspenseQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'

import { showsBrowseShowsOptions } from '@/client/@tanstack/react-query.gen'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Empty, EmptyDescription, EmptyHeader, EmptyTitle } from '@/components/ui/empty'
import { Skeleton } from '@/components/ui/skeleton'
import { formatShowTime } from '@/lib/format'
import { pageHead } from '@/lib/page-head'
import { strings } from '@/strings'

// The Shows still ahead (`GET /shows`), soonest first; kept a minute (frontend design 3, "How fresh each query must be").
// The loader and the component read it through these same options. 04-11 is the plain list; F2 adds search, filters,
// cards with Posters and prices, and the page numbers.
function showListOptions() {
  return { ...showsBrowseShowsOptions(), staleTime: 60_000 }
}

export const Route = createFileRoute('/_authed/shows/')({
  head: () => pageHead(strings.pages.shows),
  loader: ({ context }) => context.queryClient.ensureQueryData(showListOptions()),
  pendingComponent: ShowListSkeleton,
  component: ShowList,
})

function ShowList() {
  const { data: page } = useSuspenseQuery(showListOptions())
  return (
    <section aria-labelledby="shows-heading" className="flex flex-col gap-xl">
      <h1 id="shows-heading" className="type-display-sm">
        {strings.pages.shows}
      </h1>
      {page.data.length === 0 ? (
        <Empty>
          <EmptyHeader>
            <EmptyTitle>{strings.showList.emptyTitle}</EmptyTitle>
            <EmptyDescription>{strings.showList.emptyText}</EmptyDescription>
          </EmptyHeader>
        </Empty>
      ) : (
        <ul className="grid gap-md sm:grid-cols-2 lg:grid-cols-3">
          {page.data.map((show) => (
            <li key={show.id}>
              <Card className="h-full">
                <CardHeader>
                  <CardTitle level={2}>{show.name}</CardTitle>
                  <CardDescription>{show.performer}</CardDescription>
                </CardHeader>
                <CardContent>
                  <p className="type-body-sm">{formatShowTime(show.startsAt)}</p>
                  <p className="type-body-sm">
                    {show.venue.name}, {show.venue.city}
                  </p>
                </CardContent>
              </Card>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

// The page's own shape, in the main area, so the header and footer do not move (frontend design 4, Page states). The
// grey boxes are hidden from a screen reader and the region says it is busy, so it hears the list once, when it arrives.
function ShowListSkeleton() {
  return (
    <section aria-labelledby="shows-heading" aria-busy="true" className="flex flex-col gap-xl">
      <h1 id="shows-heading" className="type-display-sm">
        {strings.pages.shows}
      </h1>
      <ul aria-hidden="true" className="grid gap-md sm:grid-cols-2 lg:grid-cols-3">
        {[0, 1, 2].map((slot) => (
          <li key={slot}>
            <Skeleton className="h-32" />
          </li>
        ))}
      </ul>
    </section>
  )
}
