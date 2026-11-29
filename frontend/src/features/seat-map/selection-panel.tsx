import { XIcon } from '@phosphor-icons/react/dist/csr/X'
import { useStore } from 'zustand'

import type { Block } from '@/client/types.gen'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'
import { formatRupees } from '@/lib/format'
import { layoutBlocks, rowLabel } from '@/lib/seat-layout'
import { strings } from '@/strings'

import { seatAt } from './hit-test'
import { ReserveRefusal } from './reserve-refusal'
import type { SelectionStore } from './selection'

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
  const layout = layoutBlocks(blocks, 0)
  return (
    <section
      aria-labelledby="selection-heading"
      className="sticky bottom-0 flex max-h-64 flex-col gap-sm overflow-y-auto rounded-sm border border-border bg-surface p-lg lg:static lg:max-h-none lg:w-80 lg:shrink-0"
    >
      <h2 id="selection-heading" className="type-headline-sm">
        {strings.seatMap.yourSeats}
      </h2>
      {seats.length === 0 && (
        <p className="type-body-sm text-muted-foreground">{strings.seatMap.noneSelected}</p>
      )}
      <ul className="flex flex-col gap-xs">
        {seats.map((index) => {
          const place = seatAt(layout, index)
          const block = place && blocks[place.block]
          if (!place || !block) return null
          const name = strings.seatMap.seat(
            block.name,
            rowLabel(place.row),
            place.seat + 1,
            formatRupees(block.price),
          )
          return (
            <li key={index} className="flex items-center justify-between gap-sm wrap-break-word">
              <span className="min-w-0 type-body-sm">{name}</span>
              <Button
                variant="secondary"
                size="icon"
                aria-label={strings.seatMap.remove(name)}
                onClick={() => selection.getState().remove([index])}
              >
                <XIcon aria-hidden />
              </Button>
            </li>
          )
        })}
      </ul>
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
