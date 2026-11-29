import * as Sentry from '@sentry/react'
import { useQuery, useSuspenseQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { useId, useState } from 'react'

import type { ShowDetail } from '@/client/types.gen'
import { Button, buttonVariants } from '@/components/ui/button'
import { serverClockOffset } from '@/lib/api'
import { meOptions } from '@/lib/me'
import { layoutBlocks, rowLabel, seatCount } from '@/lib/seat-layout'
import { toastError } from '@/lib/toast'
import { useServerNow } from '@/lib/use-countdown'
import { strings } from '@/strings'

import { Announcer, type Taken } from './announcer'
import type { SavedView } from './camera'
import { seatAt, type SeatPlace } from './hit-test'
import { Legend } from './legend'
import { seatMapOptions } from './queries'
import { SeatCanvas } from './seat-canvas'
import { freeCount, isFree, type SeatStates } from './seat-state'
import { createSelectionStore, type SelectionStore } from './selection'
import { SelectionPanel } from './selection-panel'
import { useSeatMapStream } from './use-seat-map-stream'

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

type AreaProps = CameraProps & { show: ShowDetail; selection: SelectionStore | undefined }

// The selected Seats that are no longer free leave the selection; returns their names, such as "C12".
function dropTaken(selection: SelectionStore, show: ShowDetail, states: SeatStates): string[] {
  const now = Date.now() + serverClockOffset()
  const taken = selection.getState().seats.filter((index) => !isFree(states, index, now))
  if (taken.length === 0) return []
  selection.getState().remove(taken)
  const layout = layoutBlocks(show.blocks, 0)
  return taken.flatMap((index) => {
    const place = seatAt(layout, index)
    return place ? [`${rowLabel(place.row)}${place.seat + 1}`] : []
  })
}

function SeatMapArea({ show, selection, ...camera }: AreaProps) {
  const count = seatCount(show.blocks)
  // Not read by itself: the stream opens first and then reads (frontend design 6). `enabled` and not `skipToken`, because
  // the feed fetches this same query and a retry would find no query function.
  const map = useQuery({ ...seatMapOptions(show.id, count), enabled: false })
  const [taken, setTaken] = useState<Taken | null>(null)
  // A selected Seat that someone else took leaves the selection, and the page says so.
  const { paused, read } = useSeatMapStream(show.id, count, (states) => {
    if (!selection) return
    const names = dropTaken(selection, show, states)
    if (names.length > 0) setTaken({ names, left: selection.getState().seats.length })
  })
  // A tap selects or unselects an available Seat; a taken one does nothing (its label already says "Taken").
  const toggle = ({ index }: SeatPlace) => {
    if (!selection || !map.data || !isFree(map.data, index, Date.now() + serverClockOffset()))
      return
    if (selection.getState().toggle(index) === 'limit') {
      toastError(strings.seatMap.limit(show.ticketLimit))
    }
  }
  if (map.isError && !map.data) return <MapFailed onRetry={read} />
  return (
    <>
      {selection && <Announcer selection={selection} taken={taken} />}
      {paused && (
        <output className="block rounded-sm bg-surface-raised p-lg">
          {strings.seatMap.paused}
        </output>
      )}
      {map.data && <SoldOut states={map.data} />}
      <Sentry.ErrorBoundary fallback={(crash) => <MapFailed onRetry={() => crash.resetError()} />}>
        <SeatCanvas
          label={strings.seatMap.canvas(show.name)}
          blocks={show.blocks}
          states={map.data}
          selection={selection}
          onSeatTap={toggle}
          {...camera}
        />
      </Sentry.ErrorBoundary>
    </>
  )
}

// Disabled with the reason, never hidden (frontend design 2): only a Buyer books. A Buyer's "Continue" is in the
// selection panel.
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

export function SeatMapPage({
  show,
  timeUp,
  ...camera
}: CameraProps & { show: ShowDetail; timeUp: boolean }) {
  const { data: me } = useSuspenseQuery(meOptions())
  const [store] = useState(() =>
    createSelectionStore(show.id, show.ticketLimit, seatCount(show.blocks)),
  )
  // Only a Buyer books, so only a Buyer selects.
  const selection = me.role === 'buyer' ? store : undefined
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
      {timeUp && (
        <output className="block rounded-sm bg-surface-raised p-lg">
          {strings.seatMap.timeUp}
        </output>
      )}
      <div className="flex flex-col gap-lg lg:flex-row lg:items-start">
        <div className="flex min-w-0 flex-1 flex-col gap-lg">
          <SeatMapArea show={show} selection={selection} {...camera} />
          <Legend />
        </div>
        {selection && <SelectionPanel selection={selection} blocks={show.blocks} />}
      </div>
      <NotABuyer />
    </div>
  )
}
