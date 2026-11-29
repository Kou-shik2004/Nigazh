import { useSuspenseQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'

import { ShowError } from '@/components/show-gone'
import { cameraSearch, searchFromView, viewFromSearch } from '@/features/seat-map/camera-search'
import { SeatMapPage } from '@/features/seat-map/seat-map-page'
import { SeatMapSkeleton } from '@/features/seat-map/seat-map-skeleton'
import { pageHead } from '@/lib/page-head'
import { showOptions } from '@/lib/show-query'
import { strings } from '@/strings'

export const Route = createFileRoute('/_authed/shows/$showId/seats')({
  validateSearch: cameraSearch,
  loader: ({ context, params }) => context.queryClient.ensureQueryData(showOptions(params.showId)),
  head: ({ loaderData }) =>
    pageHead(loaderData ? strings.seatMap.title(loaderData.name) : strings.pages.show),
  pendingComponent: SeatMapSkeleton,
  errorComponent: ShowError,
  component: Seats,
})

function Seats() {
  const { showId } = Route.useParams()
  const { data } = useSuspenseQuery(showOptions(showId))
  const search = Route.useSearch()
  const navigate = Route.useNavigate()
  return (
    <SeatMapPage
      key={showId}
      show={data}
      initialView={viewFromSearch(search)}
      // Replaces the history entry, so zoom steps do not fill Back and Forward (frontend design 5).
      onViewChange={(view) =>
        void navigate({ search: searchFromView(view), replace: true, resetScroll: false })
      }
    />
  )
}
