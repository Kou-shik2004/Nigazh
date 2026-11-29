import { type KeyboardEvent, type Ref } from 'react'
import { useStore } from 'zustand'
import { createStore } from 'zustand/vanilla'

import type { Block } from '@/client/types.gen'
import { formatRupees } from '@/lib/format'
import { layoutBlocks, rowLabel } from '@/lib/seat-layout'
import { useServerNow } from '@/lib/use-countdown'
import { strings } from '@/strings'

import { seatAt, type SeatPlace } from './hit-test'
import { movedIndex } from './keyboard'
import { isFree, type SeatStates } from './seat-state'
import type { SelectionStore } from './selection'

// Where nothing can be selected, an always empty selection, so the hook below is not conditional.
const nothing = createStore(() => ({ seats: [] as number[] }))

type Props = {
  ref: Ref<HTMLButtonElement>
  blocks: Block[]
  states: SeatStates | undefined
  selection: SelectionStore | undefined
  index: number
  onMove: (index: number) => void
  onPick: (place: SeatPlace) => void
  onZoom: (direction: 'in' | 'out') => void
  onFocusChange: (focused: boolean) => void
}

// The canvas's accessible path (frontend design 5): one real button over the focused Seat, the map's only tab stop. The
// controller puts it there; taps go through it to the canvas.
export function FocusSeat({ ref, blocks, states, selection, index, ...on }: Props) {
  const now = useServerNow()
  const selected = useStore(selection ?? nothing, (state) => state.seats.includes(index))
  const layout = layoutBlocks(blocks, 0)
  const place = seatAt(layout, index)
  const block = place && blocks[place.block]
  if (!place || !block) return null
  const taken = states !== undefined && !isFree(states, index, now)

  function key(event: KeyboardEvent) {
    if (event.key === '+' || event.key === '=') on.onZoom('in')
    else if (event.key === '-') on.onZoom('out')
    else {
      const next = place && movedIndex(layout, place, event.key)
      if (next === null) return
      on.onMove(next)
    }
    event.preventDefault()
  }

  return (
    <button
      ref={ref}
      type="button"
      aria-label={strings.seatMap.focusSeat(
        block.name,
        rowLabel(place.row),
        place.seat + 1,
        formatRupees(block.price),
        taken,
      )}
      aria-pressed={selected}
      aria-disabled={taken}
      onClick={() => on.onPick(place)}
      onKeyDown={key}
      onFocus={() => on.onFocusChange(true)}
      onBlur={() => on.onFocusChange(false)}
      // The bottom margin keeps it above the phone's selection panel when the page scrolls to it (WCAG 2.4.11).
      className="pointer-events-none absolute top-0 left-0 size-11 scroll-mb-64 rounded-sm lg:scroll-mb-0"
    />
  )
}
