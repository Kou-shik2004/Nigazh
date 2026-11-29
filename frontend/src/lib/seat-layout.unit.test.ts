import { describe, expect, it } from 'vitest'

import { layoutBlocks, rowLabel, seatCount, seatIndex } from './seat-layout'

// Two Blocks worked out by hand from the backend's numbering (low-level 2): Block by Block, row by row, from 0.
const blocks = [
  { rowCount: 2, seatsPerRow: 3 },
  { rowCount: 4, seatsPerRow: 5 },
]

describe('the layout of a Show', () => {
  it.each([
    [0, 0, 0, 0],
    [0, 1, 2, 5],
    [1, 0, 0, 6],
    [1, 1, 0, 11],
    [1, 3, 4, 25],
  ])('numbers Block %i, row %i, seat %i as %i', (block, row, seat, index) => {
    expect(seatIndex(blocks, block, row, seat)).toBe(index)
  })

  it('counts every Seat and names rows from A', () => {
    expect(seatCount(blocks)).toBe(26)
    expect([rowLabel(0), rowLabel(25)]).toEqual(['A', 'Z'])
  })

  it('stacks the Blocks in order, centred, with the gap above each', () => {
    expect(layoutBlocks(blocks, 2)).toEqual({
      width: 5,
      height: 10,
      blocks: [
        { firstIndex: 0, x: 1, y: 2, width: 3, height: 2 },
        { firstIndex: 6, x: 0, y: 6, width: 5, height: 4 },
      ],
    })
  })
})
