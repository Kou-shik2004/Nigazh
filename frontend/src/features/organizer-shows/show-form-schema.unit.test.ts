import { describe, expect, it } from 'vitest'

import { newShowValues, showSchema, toShowRequest } from './show-form-schema'

const block = { name: 'Gold', rowCount: 25, seatsPerRow: 200, price: '2500' }

const values = {
  ...newShowValues(),
  venueId: '8d2f5d52-1b0c-4a3e-8c47-0f6b1e3a9d10',
  name: 'Midnight Ragas',
  performer: 'Arijit Singh',
  startsAt: '2026-12-06T02:00',
  bookingOpensAt: '2026-11-25T10:00',
  refundDeadline: '2026-12-01T05:30',
  // 3 × 25 × 200 = 15,000 Seats.
  blocks: [block, block, block],
}

const refused = (given: unknown) => {
  const result = showSchema.safeParse(given)
  return result.success ? [] : result.error.issues.map((issue) => issue.path.join('.'))
}

describe("the Show form's rules", () => {
  it('accepts exactly 15,000 Seats and refuses 15,001', () => {
    expect(refused(values)).toEqual([])
    const one = { name: 'Extra', rowCount: 1, seatsPerRow: 1, price: '10' }
    expect(refused({ ...values, blocks: [...values.blocks, one] })).toEqual(['blocks'])
  })

  it.each([
    ['bookingOpensAt', { bookingClosesAt: '2026-11-25T09:59' }],
    ['bookingClosesAt', { bookingClosesAt: '2026-12-06T02:01' }],
    ['refundDeadline', { refundDeadline: '2026-12-06T02:01' }],
    // With no closing time, booking closes at the start, so it may not open after the start.
    ['bookingOpensAt', { bookingOpensAt: '2026-12-06T02:01' }],
    ['blocks.0.price', { blocks: [{ ...block, price: '10.001' }] }],
    ['blocks.0.price', { blocks: [{ ...block, price: '0' }] }],
    ['blocks.0.price', { blocks: [{ ...block, price: '500000.01' }] }],
    ['blocks.0.rowCount', { blocks: [{ ...block, rowCount: 27 }] }],
    ['blocks', { blocks: [] }],
  ])('refuses %s: %o', (path, change) => {
    expect(refused({ ...values, ...change })).toContain(path)
  })

  it('accepts times exactly at their limits', () => {
    expect(
      refused({
        ...values,
        bookingClosesAt: '2026-11-25T10:00',
        refundDeadline: '2026-12-06T02:00',
      }),
    ).toEqual([])
  })

  it('sends India times as UTC and empty optional fields as null', () => {
    expect(toShowRequest({ ...values, description: '  ', blocks: [block] })).toEqual({
      venueId: '8d2f5d52-1b0c-4a3e-8c47-0f6b1e3a9d10',
      name: 'Midnight Ragas',
      performer: 'Arijit Singh',
      description: null,
      startsAt: '2026-12-05T20:30:00.000Z',
      bookingOpensAt: '2026-11-25T04:30:00.000Z',
      bookingClosesAt: null,
      refundDeadline: '2026-12-01T00:00:00.000Z',
      ticketLimit: 4,
      queueEnabled: false,
      blocks: [block],
    })
  })
})
