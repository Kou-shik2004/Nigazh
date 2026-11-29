import { describe, expect, it } from 'vitest'

import { mainAction } from './main-action'

// Booking opens at 10:00 UTC and closes at 18:00; the Show starts at 20:00. The queue opens 30 minutes before booking,
// at 09:30.
const show = {
  status: 'published' as const,
  queueEnabled: false,
  bookingOpensAt: '2026-12-01T10:00:00Z',
  bookingClosesAt: '2026-12-01T18:00:00Z',
  startsAt: '2026-12-01T20:00:00Z',
}
const queued = { ...show, queueEnabled: true }
const at = (time: string) => Date.parse(`2026-12-01T${time}Z`)

describe('the one main action of a Show page', () => {
  it.each([
    ['a cancelled Show', { ...show, status: 'cancelled' as const }, '12:00:00', 'cancelled'],
    ['no queue, a second before the opening', show, '09:59:59', 'opensLater'],
    ['no queue, at the opening', show, '10:00:00', 'pickSeats'],
    ['no queue, a second before the close', show, '17:59:59', 'pickSeats'],
    ['no queue, at the close', show, '18:00:00', 'closed'],
    ['queue, a second before it opens', queued, '09:29:59', 'queueOpensLater'],
    ['queue, as it opens', queued, '09:30:00', 'joinQueue'],
    ['queue, at the booking opening', queued, '10:00:00', 'joinQueue'],
    ['queue, a second before the close', queued, '17:59:59', 'joinQueue'],
    ['queue, at the close', queued, '18:00:00', 'closed'],
  ])('%s', (_case, subject, time, kind) => {
    expect(mainAction(subject, at(time)).kind).toBe(kind)
  })

  // A Show whose booking runs up to its start.
  const toStart = { ...show, bookingClosesAt: '2026-12-01T21:00:00Z' }

  it.each([
    ['19:59:59', 'pickSeats'],
    ['20:00:00', 'closed'],
  ])('at %s, around the start', (time, kind) => {
    expect(mainAction(toStart, at(time)).kind).toBe(kind)
  })

  it('counts down to the booking opening, or to the queue opening', () => {
    expect(mainAction(show, at('09:00:00'))).toEqual({
      kind: 'opensLater',
      until: at('10:00:00'),
    })
    expect(mainAction(queued, at('09:00:00'))).toEqual({
      kind: 'queueOpensLater',
      until: at('09:30:00'),
    })
  })
})
