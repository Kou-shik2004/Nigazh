import type { layoutBlocks } from '@/lib/seat-layout'

// Finding a Seat by maths (frontend design 5, hit testing). All positions are layout units: one Seat pitch is 1.

export type Layout = ReturnType<typeof layoutBlocks>

// `block`, `row` and `seat` count from 0; `x` and `y` are the middle of the Seat.
export type SeatPlace = {
  index: number
  block: number
  row: number
  seat: number
  x: number
  y: number
}

function placeIn(layout: Layout, block: number, row: number, seat: number): SeatPlace | null {
  const box = layout.blocks[block]
  if (!box || row < 0 || row >= box.height || seat < 0 || seat >= box.width) return null
  return {
    index: box.firstIndex + row * box.width + seat,
    block,
    row,
    seat,
    x: box.x + seat + 0.5,
    y: box.y + row + 0.5,
  }
}

// The Seat under a point, or `null` in a gap or beside a narrower Block. The whole pitch counts as its Seat. The Blocks
// are stacked, so the one at `y` is found by halving.
export function hitTest(layout: Layout, x: number, y: number): SeatPlace | null {
  let low = 0
  let high = layout.blocks.length - 1
  while (low <= high) {
    const middle = (low + high) >> 1
    const box = layout.blocks[middle]
    if (!box) return null
    if (y < box.y) high = middle - 1
    else if (y >= box.y + box.height) low = middle + 1
    else return placeIn(layout, middle, Math.floor(y - box.y), Math.floor(x - box.x))
  }
  return null
}

export function seatAt(layout: Layout, index: number): SeatPlace | null {
  const block = layout.blocks.findIndex(
    (box) => index >= box.firstIndex && index < box.firstIndex + box.width * box.height,
  )
  const box = layout.blocks[block]
  if (!box) return null
  const within = index - box.firstIndex
  return placeIn(layout, block, Math.floor(within / box.width), within % box.width)
}
