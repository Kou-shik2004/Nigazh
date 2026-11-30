import { createFileRoute } from '@tanstack/react-router'

import { endsBeforeStart, showListOptions, showSearch } from '@/features/show-list/search'
import { ShowList } from '@/features/show-list/show-list'
import { pageHead } from '@/lib/page-head'
import { strings } from '@/strings'

export const Route = createFileRoute('/_authed/shows/')({
  head: () => pageHead(strings.pages.shows),
  validateSearch: showSearch,
  loaderDeps: ({ search }) => search,
  // Starts the read as the route is entered (or a link to it hovered) and does not wait for it: the page draws its own
  // loading state, so the search box stays on screen and keeps the focus while a new search loads.
  loader: ({ context, deps }) => {
    if (!endsBeforeStart(deps)) void context.queryClient.prefetchQuery(showListOptions(deps))
  },
  component: ShowListPage,
})

function ShowListPage() {
  const search = Route.useSearch()
  const navigate = Route.useNavigate()
  return (
    <section aria-labelledby="shows-heading" className="flex flex-col gap-xl">
      <h1 id="shows-heading" className="type-headline-lg">
        {strings.pages.shows}
      </h1>
      <ShowList
        search={search}
        // A filter replaces the history entry (standard 11, F10) and starts again at the first page.
        onChange={(changes) =>
          void navigate({
            search: (previous) => ({ ...previous, ...changes, page: undefined }),
            replace: true,
            resetScroll: false,
          })
        }
        onClear={() => void navigate({ search: {}, replace: true, resetScroll: false })}
      />
    </section>
  )
}
