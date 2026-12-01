import { XIcon } from '@phosphor-icons/react/dist/csr/X'
import { useStore } from 'zustand'

import type { Block } from '@/client/types.gen'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { formatRupees } from '@/lib/format'
import { layoutBlocks, rowLabel } from '@/lib/seat-layout'
import { strings } from '@/strings'

import { seatAt } from './hit-test'
import { ReserveRefusal } from './reserve-refusal'
import type { SelectionStore } from './selection'

type Row = { block: Block; row: number; seats: { index: number; number: number }[] }

// The chosen Seats, one entry for each row of each Block.
function byRow(seats: number[], blocks: Block[]): [string, Row][] {
  const layout = layoutBlocks(blocks, 0)
  const rows = new Map<string, Row>()
  for (const index of seats.toSorted((a, b) => a - b)) {
    const place = seatAt(layout, index)
    const block = place && blocks[place.block]
    if (!place || !block) continue
    const key = `${place.block}-${place.row}`
    const row = rows.get(key) ?? { block, row: place.row, seats: [] }
    row.seats.push({ index, number: place.seat + 1 })
    rows.set(key, row)
  }
  return [...rows]
}

// "Remove Gold · Row A · Seat 1 · ₹500": the button's name and its tooltip.
function removeName(row: Row, number: number) {
  const price = formatRupees(row.block.price)
  return strings.seatMap.remove(
    strings.seatMap.seat(row.block.name, rowLabel(row.row), number, price),
  )
}

// The chosen Seats (frontend design 5): beside the map on wide screens, at the bottom of the screen on phones. A plain
// region, not a dialog: the map stays usable. Only Block prices; the total with fees is the server's, at checkout.
export function SelectionPanel({
  selection,
  blocks,
  onContinue,
  pending,
  error,
}: {
  selection: SelectionStore
  blocks: Block[]
  onContinue: (seats: number[]) => void
  pending: boolean
  error: unknown
}) {
  const seats = useStore(selection, (state) => state.seats)
  const rows = byRow(seats, blocks)
  return (
    <section
      aria-labelledby="selection-heading"
      className="sticky bottom-0 flex max-h-64 flex-col gap-sm overflow-y-auto rounded-lg border border-border bg-surface p-lg lg:static lg:max-h-none lg:w-80 lg:shrink-0"
    >
      <h2 id="selection-heading" className="type-headline-sm">
        {strings.seatMap.yourSeats}
      </h2>
      {seats.length === 0 && (
        <p className="type-body-sm text-muted-foreground">{strings.seatMap.noneSelected}</p>
      )}
      <ul className="flex flex-col gap-md">
        {rows.map(([key, row]) => (
          <li key={key} className="flex flex-col gap-xs wrap-break-word">
            <p className="flex flex-wrap justify-between gap-x-sm type-body-sm">
              <span className="type-label-lg">
                {strings.seatMap.group(row.block.name, rowLabel(row.row))}
              </span>
              <span className="type-label-md">
                {strings.seatMap.each(formatRupees(row.block.price))}
              </span>
            </p>
            <div className="flex flex-wrap gap-xs">
              {row.seats.map(({ index, number }) => (
                <span key={index} className="animate-in zoom-in-90 fade-in-0">
                  <Tooltip>
                    <TooltipTrigger
                      render={
                        <Button
                          variant="secondary"
                          aria-label={removeName(row, number)}
                          onClick={() => selection.getState().remove([index])}
                        />
                      }
                    >
                      {strings.seatMap.seatNumber(number)}
                      <XIcon aria-hidden />
                    </TooltipTrigger>
                    <TooltipContent>{removeName(row, number)}</TooltipContent>
                  </Tooltip>
                </span>
              ))}
            </div>
          </li>
        ))}
      </ul>
      {seats.length > 0 && (
        <p className="type-headline-sm">{strings.seatMap.selectedCount(seats.length)}</p>
      )}
      <ReserveRefusal error={error} />
      <Button
        disabled={seats.length === 0 || pending}
        focusableWhenDisabled={pending}
        aria-busy={pending}
        onClick={() => onContinue(seats)}
      >
        {pending && <Spinner />}
        {strings.seatMap.continue}
      </Button>
    </section>
  )
}
