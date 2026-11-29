import { useStore } from 'zustand'

import { strings } from '@/strings'

import type { SelectionStore } from './selection'

// What a stream change took away, with how many Seats stayed selected then.
export type Taken = { names: string[]; left: number }

// The polite live region (frontend design 5, WCAG 4.1.3): the selection count, and a selected Seat someone else took.
export function Announcer({
  selection,
  taken,
}: {
  selection: SelectionStore
  taken: Taken | null
}) {
  const count = useStore(selection, (state) => state.seats.length)
  // The news is dropped once the person changes the selection, so it is not read out again.
  const news = taken && taken.left === count ? taken.names.map(strings.seatMap.justTaken) : []
  return (
    <output className="sr-only">{[...news, strings.seatMap.selectedCount(count)].join(' ')}</output>
  )
}
