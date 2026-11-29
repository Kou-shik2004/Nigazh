import type { Layout, SeatPlace } from './hit-test'

// Moving the focused Seat (frontend design 5, "Keyboard and screen readers"; the W3C grid pattern's keys).

const PAGE_ROWS = 10

// The Seat in the row `rows` further down (up when negative), across Blocks, nearest to the same place from side to side.
function inAnotherRow(layout: Layout, place: SeatPlace, rows: number): number {
  const all = layout.blocks.flatMap((box) =>
    Array.from({ length: box.height }, (_, row) => ({ box, row })),
  )
  const here = all.findIndex(
    ({ box, row }) => box === layout.blocks[place.block] && row === place.row,
  )
  const there = all[Math.min(Math.max(here + rows, 0), all.length - 1)]
  if (!there) return place.index
  const { box, row } = there
  const seat = Math.min(Math.max(Math.floor(place.x - box.x), 0), box.width - 1)
  return box.firstIndex + row * box.width + seat
}

// The index the key moves to, or `null` for a key that moves nothing.
export function movedIndex(layout: Layout, place: SeatPlace, key: string): number | null {
  const width = layout.blocks[place.block]?.width ?? 1
  const first = place.index - place.seat
  const moves: Record<string, () => number> = {
    ArrowLeft: () => first + Math.max(place.seat - 1, 0),
    ArrowRight: () => first + Math.min(place.seat + 1, width - 1),
    Home: () => first,
    End: () => first + width - 1,
    ArrowUp: () => inAnotherRow(layout, place, -1),
    ArrowDown: () => inAnotherRow(layout, place, 1),
    PageUp: () => inAnotherRow(layout, place, -PAGE_ROWS),
    PageDown: () => inAnotherRow(layout, place, PAGE_ROWS),
  }
  return moves[key]?.() ?? null
}
