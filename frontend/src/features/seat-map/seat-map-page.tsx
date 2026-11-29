import * as Sentry from '@sentry/react'
import { useQuery, useSuspenseQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { useId } from 'react'

import type { ShowDetail } from '@/client/types.gen'
import { Button, buttonVariants } from '@/components/ui/button'
import { meOptions } from '@/lib/me'
import { seatCount } from '@/lib/seat-layout'
import { useServerNow } from '@/lib/use-countdown'
import { strings } from '@/strings'

import type { SavedView } from './camera'
import { Legend } from './legend'
import { seatMapOptions } from './queries'
import { SeatCanvas } from './seat-canvas'
import { freeCount, type SeatStates } from './seat-state'

function MapFailed({ onRetry }: { onRetry: () => void }) {
  return (
    <div role="alert" className="flex flex-col items-start gap-sm">
      <p>{strings.seatMap.failed}</p>
      <Button variant="secondary" onClick={onRetry}>
        {strings.seatMap.tryAgain}
      </Button>
    </div>
  )
}

function SoldOut({ states }: { states: SeatStates }) {
  const now = useServerNow()
  if (freeCount(states, 0, states.state.length, now) > 0) return null
  return (
    <output className="block rounded-sm bg-surface-raised p-lg">{strings.seatMap.soldOut}</output>
  )
}

// The canvas fails alone, with its own "Try again" (frontend design 7): the rest of the page keeps working.
type CameraProps = { initialView: SavedView; onViewChange: (view: SavedView) => void }

function SeatMapArea({ show, ...camera }: CameraProps & { show: ShowDetail }) {
  const map = useQuery(seatMapOptions(show.id, seatCount(show.blocks)))
  if (map.isError && !map.data) return <MapFailed onRetry={() => void map.refetch()} />
  return (
    <>
      {map.data && <SoldOut states={map.data} />}
      <Sentry.ErrorBoundary fallback={(crash) => <MapFailed onRetry={() => crash.resetError()} />}>
        <SeatCanvas
          label={strings.seatMap.canvas(show.name)}
          blocks={show.blocks}
          states={map.data}
          {...camera}
        />
      </Sentry.ErrorBoundary>
    </>
  )
}

// Disabled with the reason, never hidden (frontend design 2): only a Buyer books. A Buyer's "Continue" comes with the
// selection (15-03).
function NotABuyer() {
  const { data: me } = useSuspenseQuery(meOptions())
  const reasonId = useId()
  if (me.role === 'buyer') return null
  return (
    <div className="flex flex-col items-start gap-sm">
      <Button disabled focusableWhenDisabled aria-describedby={reasonId}>
        {strings.seatMap.continue}
      </Button>
      <p id={reasonId} className="type-body-sm text-muted-foreground">
        {strings.showPage.buyerOnly}
      </p>
    </div>
  )
}

export function SeatMapPage({ show, ...camera }: CameraProps & { show: ShowDetail }) {
  return (
    <div className="flex flex-col gap-lg">
      <header className="flex flex-col items-start gap-xs wrap-break-word">
        <h1 className="type-headline-md">{strings.seatMap.heading}</h1>
        <p className="type-body-md">{show.name}</p>
        <Link
          to="/shows/$showId"
          params={{ showId: show.id }}
          className={buttonVariants({ variant: 'link' })}
        >
          {strings.seatMap.back}
        </Link>
      </header>
      <SeatMapArea show={show} {...camera} />
      <Legend />
      <NotABuyer />
    </div>
  )
}
