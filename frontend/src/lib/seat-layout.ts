// The layout of a Show's Seats (frontend design 5): pure maths from its Blocks, used by the Show form's preview and by
// the seat map. Positions are in Seat pitches: one Seat is 1 wide and 1 tall.
export type LayoutBlock = { rowCount: number; seatsPerRow: number }

const sizeOf = (block: LayoutBlock) => block.rowCount * block.seatsPerRow

export function seatCount(blocks: LayoutBlock[]): number {
  return blocks.reduce((total, block) => total + sizeOf(block), 0)
}

// A row's letter, from 0. A Block has at most 26 rows, and each Block starts again at A (the backend's `INSERT_SEATS`).
export function rowLabel(row: number): string {
  return String.fromCharCode(65 + row)
}

// A Seat's name on the wire (02-api, D5): Block by Block, row by row, from 0. It must match the backend's numbering.
export function seatIndex(blocks: LayoutBlock[], block: number, row: number, seat: number): number {
  return seatCount(blocks.slice(0, block)) + row * (blocks[block]?.seatsPerRow ?? 0) + seat
}

// The Blocks stacked top to bottom in the Organizer's order, each centred, with `gap` above it for its name and price.
export function layoutBlocks(blocks: LayoutBlock[], gap: number) {
  const width = Math.max(0, ...blocks.map((block) => block.seatsPerRow))
  let firstIndex = 0
  let top = 0
  const placed = blocks.map((block) => {
    const box = {
      firstIndex,
      x: (width - block.seatsPerRow) / 2,
      y: top + gap,
      width: block.seatsPerRow,
      height: block.rowCount,
    }
    firstIndex += sizeOf(block)
    top = box.y + box.height
    return box
  })
  return { width, height: top, blocks: placed }
}
