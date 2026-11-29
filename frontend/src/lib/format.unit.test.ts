import { describe, expect, it } from 'vitest'

import { formatShowTime, istToUtc, utcToIst } from '@/lib/format'

// Frontend design 3, the dates row: dates arrive in UTC and are always shown in India time (`Asia/Kolkata`), whatever
// the device's zone. India is UTC+5:30 all year, so every expected text is the UTC time plus 5 hours 30 minutes,
// worked out by hand. `npm test` runs with TZ=UTC, so a formatter that used the device's zone would show the UTC day.
describe('formatShowTime', () => {
  it.each([
    // The UTC date is the 5th and the Indian date is the 6th: the case a wrong zone gets wrong.
    ['2026-12-05T20:30:00Z', '6 Dec 2026, 2:00 am'],
    // One second before midnight in India, and midnight itself.
    ['2026-12-05T18:29:59Z', '5 Dec 2026, 11:59 pm'],
    ['2026-12-05T18:30:00Z', '6 Dec 2026, 12:00 am'],
    ['2026-12-05T12:00:00Z', '5 Dec 2026, 5:30 pm'],
  ])('shows %s as %s', (utc, expected) => {
    expect(formatShowTime(utc)).toBe(expected)
  })
})

describe("the Show form's India times", () => {
  it.each([
    ['2026-12-06T02:00', '2026-12-05T20:30:00.000Z'],
    ['2027-01-01T00:00', '2026-12-31T18:30:00.000Z'],
  ])('reads %s in India as %s', (typed, utc) => {
    expect(istToUtc(typed)).toBe(utc)
    expect(utcToIst(utc)).toBe(typed)
  })

  it('shows an API time without milliseconds in the same field', () => {
    expect(utcToIst('2026-12-05T18:30:00Z')).toBe('2026-12-06T00:00')
  })
})
