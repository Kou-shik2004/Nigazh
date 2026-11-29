import { useSuspenseQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useState } from 'react'
import { z } from 'zod'

import { ShowError } from '@/components/show-gone'
import { cameraSearch, searchFromView, viewFromSearch } from '@/features/seat-map/camera-search'
import { SeatMapPage } from '@/features/seat-map/seat-map-page'
import { SeatMapSkeleton } from '@/features/seat-map/seat-map-skeleton'
import { pageHead } from '@/lib/page-head'
import { showOptions } from '@/lib/show-query'
import { strings } from '@/strings'

export const Route = createFileRoute('/_authed/shows/$showId/seats')({
  // `timeUp` is set by the checkout page when the Reservation ran out there, `admitted` by the queue page.
  validateSearch: cameraSearch.extend({
    timeUp: z.boolean().optional().catch(undefined),
    admitted: z.boolean().optional().catch(undefined),
  }),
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
  // Said once: kept for this visit, and taken out of the address so a reload or Back does not say it again.
  const [timeUp] = useState(search.timeUp ?? false)
  const [admitted] = useState(search.admitted ?? false)
  useEffect(() => {
    if (search.timeUp === undefined && search.admitted === undefined) return
    void navigate({
      search: (old) => ({ ...old, timeUp: undefined, admitted: undefined }),
      replace: true,
      resetScroll: false,
    })
  }, [search.timeUp, search.admitted, navigate])
  return (
    <SeatMapPage
      key={showId}
      show={data}
      initialView={viewFromSearch(search)}
      timeUp={timeUp}
      admitted={admitted}
      // Replaces the history entry, so zoom steps do not fill Back and Forward (frontend design 5).
      onViewChange={(view) =>
        void navigate({
          search: (old) => ({ ...old, ...searchFromView(view) }),
          replace: true,
          resetScroll: false,
        })
      }
    />
  )
}
