import { describe, expect, it } from 'vitest'

import { shouldReload } from '@/lib/chunk-reload'

// The rule of frontend design 7, E8: one reload, at most every 10 seconds, and only while the router is going to
// another page. The times are written out in milliseconds; none is read from the code under test.
describe('shouldReload', () => {
  const now = 1_700_000_000_000

  it('reloads when the router is navigating and nothing was reloaded before', () => {
    expect(shouldReload({ now, lastReload: null, navigating: true })).toBe(true)
  })

  it.each([
    ['one millisecond before the cooldown ends', 9_999, false],
    ['exactly when the cooldown ends', 10_000, true],
    ['after the cooldown', 10_001, true],
    ['right after the last reload', 0, false],
  ])('%s', (_name, elapsed, expected) => {
    expect(shouldReload({ now, lastReload: now - elapsed, navigating: true })).toBe(expected)
  })

  // A hover preload fails the same way, but reloading would throw away the page the person is on (E8).
  it.each([null, now - 60_000])(
    'never reloads when the router is not navigating (last reload %s)',
    (lastReload) => {
      expect(shouldReload({ now, lastReload, navigating: false })).toBe(false)
    },
  )
})
