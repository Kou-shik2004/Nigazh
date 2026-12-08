import * as Sentry from '@sentry/react'
import { useQuery, useSuspenseQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { useId, useState } from 'react'

import type { ShowDetail } from '@/client/types.gen'
import { Button, buttonVariants } from '@/components/ui/button'
import { serverClockOffset } from '@/lib/api'
import { ApiError } from '@/lib/errors'
import { formatRupees, formatShowTime } from '@/lib/format'
import { meOptions } from '@/lib/me'
import { layoutBlocks, rowLabel, seatCount } from '@/lib/seat-layout'
import { toastError } from '@/lib/toast'
import { useServerNow } from '@/lib/use-countdown'
import { strings } from '@/strings'

import { Announcer, type Taken } from './announcer'
import { BestAvailable } from './best-available'
import type { SavedView } from './camera'
import { seatAt, type SeatPlace } from './hit-test'
import { Legend } from './legend'
import { PassEnd } from './pass-end'
import { seatMapOptions } from './queries'
import { useReserve, useToCheckout, useToQueue } from './reserve'
import { ReserveCheck } from './reserve-check'
import { SeatCanvas } from './seat-canvas'
import { freeCount, isFree, type SeatStates } from './seat-state'
import { createSelectionStore, type SelectionStore } from './selection'
import { SelectionPanel } from './selection-panel'
import { usePass } from './use-pass'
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

type AreaProps = CameraProps & {
  show: ShowDetail
  selection: SelectionStore | undefined
  live: LiveSeatMap
}

// The selected Seats that are no longer free leave the selection; returns their names, such as "C12".
function dropTaken(selection: SelectionStore, show: ShowDetail, states: SeatStates): string[] {
  const now = Date.now() + serverClockOffset()
  const { seats, sending } = selection.getState()
  const taken = seats.filter((index) => !sending.includes(index) && !isFree(states, index, now))
  if (taken.length === 0) return []
  selection.getState().remove(taken)
  const layout = layoutBlocks(show.blocks, 0)
  return taken.flatMap((index) => {
    const place = seatAt(layout, index)
    return place ? [`${rowLabel(place.row)}${place.seat + 1}`] : []
  })
}

type LiveSeatMap = ReturnType<typeof useLiveSeatMap>

// The map's states, kept current: read by the canvas, and again after a reserve is refused for a taken Seat.
function useLiveSeatMap(
  show: ShowDetail,
  selection: SelectionStore | undefined,
  onAdmitted: (data: string) => void,
) {
  const count = seatCount(show.blocks)
  // Not read by itself: the stream opens first and then reads (frontend design 6). `enabled` and not `skipToken`, because
  // the feed fetches this same query and a retry would find no query function.
  const map = useQuery({ ...seatMapOptions(show.id, count), enabled: false })
  const [taken, setTaken] = useState<Taken | null>(null)
  // A selected Seat that someone else took leaves the selection, and the page says so.
  const { paused, read } = useSeatMapStream(
    show.id,
    count,
    (states) => {
      if (!selection) return
      const names = dropTaken(selection, show, states)
      if (names.length > 0) setTaken({ names, left: selection.getState().seats.length })
    },
    onAdmitted,
  )
  return { map, paused, read, taken }
}

// How many of the Seats a reserve asked for were no longer free (frontend design 5), once the map is read again.
function TakenNotice({ states, asked }: { states: SeatStates; asked: number[] }) {
  const now = useServerNow()
  const count = asked.filter((index) => !isFree(states, index, now)).length
  if (count === 0) return null
  return (
    <output className="block rounded-sm bg-surface-raised p-lg">
      {strings.seatMap.pickAgain(count)}
    </output>
  )
}

function SeatMapArea({ show, selection, live, ...camera }: AreaProps) {
  const { map, paused, read, taken } = live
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

// A Buyer's side of the map: the chosen Seats with "Continue", and best available (frontend design 5). Outside the
// canvas's error boundary, so both still reserve when the canvas has failed.
function BuyerSide({
  show,
  selection,
  onContinue,
  reserve,
  best,
}: {
  show: ShowDetail
  selection: SelectionStore
  onContinue: (seats: number[]) => void
  reserve: ReturnType<typeof useReserve>
  best: ReturnType<typeof useReserve>
}) {
  // One reserve at a time: a second would replace the first one's Seats.
  const busy = reserve.isPending || best.isPending
  return (
    // `contents` on a phone, so the panel can stick to the bottom of the whole page.
    <div className="contents lg:flex lg:w-80 lg:shrink-0 lg:flex-col lg:gap-lg">
      <SelectionPanel
        selection={selection}
        blocks={show.blocks}
        onContinue={onContinue}
        pending={busy}
        error={reserve.error}
      />
      <BestAvailable show={show} reserve={best} busy={busy} />
    </div>
  )
}

// The two reserves of the page, "Continue" and best available, and sending either again with a check's token.
function useReserves(show: ShowDetail, selection: SelectionStore | undefined, read: () => void) {
  const reserve = useReserve(selection)
  const best = useReserve()
  const toCheckout = useToCheckout(show.id)
  const toQueue = useToQueue(show.id)
  // The Seats of the last reserve that was refused because one of them was taken.
  const [asked, setAsked] = useState<number[]>([])
  const onContinue = (seats: number[], token?: string) => {
    if (reserve.isPending || best.isPending) return
    setAsked([])
    reserve.mutate(
      {
        path: { showId: show.id },
        body: { seats },
        headers: token ? { 'Captcha-Token': token } : undefined,
      },
      {
        onSuccess: toCheckout,
        onError: (error) => {
          toQueue(error)
          if (!(error instanceof ApiError) || error.code !== 'SEAT_TAKEN') return
          setAsked(seats)
          read()
        },
      },
    )
  }
  const retryBest = (token: string) => {
    if (!best.variables || reserve.isPending || best.isPending) return
    best.mutate(
      { ...best.variables, headers: { 'Captcha-Token': token } },
      { onSuccess: toCheckout, onError: toQueue },
    )
  }
  return { reserve, best, asked, onContinue, retryBest }
}

export function SeatMapPage({
  show,
  timeUp,
  admitted,
  ...camera
}: CameraProps & { show: ShowDetail; timeUp: boolean; admitted: boolean }) {
  const { data: me } = useSuspenseQuery(meOptions())
  const [store] = useState(() =>
    createSelectionStore(show.id, show.ticketLimit, seatCount(show.blocks)),
  )
  // Only a Buyer books, so only a Buyer selects.
  const selection = me.role === 'buyer' ? store : undefined
  const pass = usePass(show.id)
  const live = useLiveSeatMap(show, selection, pass.receive)
  const { reserve, best, asked, onContinue, retryBest } = useReserves(show, selection, live.read)
  return (
    <div className="flex flex-col gap-lg">
      <header className="flex flex-wrap items-end justify-between gap-sm wrap-break-word">
        <div className="min-w-0">
          <h1 className="type-headline-lg">{strings.seatMap.heading}</h1>
          <p className="type-body-md">
            {show.name} · <span className="type-label-md">{formatShowTime(show.startsAt)}</span>
          </p>
        </div>
        <Link
          to="/shows/$showId"
          params={{ showId: show.id }}
          className={buttonVariants({ variant: 'secondary' })}
        >
          {strings.seatMap.back}
        </Link>
      </header>
      {pass.endsAt !== null && <PassEnd key={pass.endsAt} showId={show.id} endsAt={pass.endsAt} />}
      {(admitted || pass.letIn) && (
        <output className="block rounded-sm bg-surface-raised p-lg">
          {strings.seatMap.admitted}
        </output>
      )}
      {timeUp && (
        <output className="block rounded-sm bg-surface-raised p-lg">
          {strings.seatMap.timeUp}
        </output>
      )}
      {live.map.data && <TakenNotice states={live.map.data} asked={asked} />}
      <ReserveCheck
        error={reserve.error}
        onToken={(token) => {
          const seats = reserve.variables?.body.seats
          if (seats) onContinue(seats, token)
        }}
      />
      <ReserveCheck error={best.error} onToken={retryBest} />
      <div className="flex flex-col gap-lg lg:flex-row lg:items-start">
        <div className="flex min-w-0 flex-1 flex-col gap-lg">
          <SeatMapArea show={show} selection={selection} live={live} {...camera} />
          <Legend />
          <ul aria-label={strings.seatMap.blockPrices} className="flex flex-wrap gap-sm">
            {show.blocks.map((block) => (
              <li
                key={block.id}
                className="rounded-full border border-border bg-surface px-md py-xs"
              >
                <span className="type-label-lg">{block.name}</span>{' '}
                <span className="type-label-md">{formatRupees(block.price)}</span>
              </li>
            ))}
          </ul>
        </div>
        {selection && (
          <BuyerSide
            show={show}
            selection={selection}
            onContinue={onContinue}
            reserve={reserve}
            best={best}
          />
        )}
      </div>
      <NotABuyer />
    </div>
  )
}
