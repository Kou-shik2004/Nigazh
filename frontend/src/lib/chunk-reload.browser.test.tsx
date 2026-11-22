import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { reloadOnStaleChunk } from '@/lib/chunk-reload'

// The key is written out here on purpose: it is what a second tab or an old build would also read.
const KEY = 'chunk-reload-at'

let stop: (() => void) | undefined
let reloads = 0

function install(navigating: boolean) {
  stop = reloadOnStaleChunk({
    isNavigating: () => navigating,
    reload: () => {
      reloads += 1
    },
  })
}

// Vite fires this on `window`, cancelable, when a dynamic import or a CSS preload fails.
function preloadError() {
  const event = new Event('vite:preloadError', { cancelable: true })
  window.dispatchEvent(event)
  return event
}

beforeEach(() => {
  sessionStorage.clear()
  reloads = 0
})

afterEach(() => {
  stop?.()
  vi.restoreAllMocks()
  vi.useRealTimers()
})

describe('reloadOnStaleChunk', () => {
  it('reloads once while the router is navigating, and keeps Vite from throwing the import error', () => {
    install(true)

    const event = preloadError()

    expect(reloads).toBe(1)
    // Cancelled only because a reload follows: Vite then lets the import resolve to nothing.
    expect(event.defaultPrevented).toBe(true)
  })

  it('writes the time of the reload, as a plain number', () => {
    vi.useFakeTimers({ now: 1_700_000_000_000, toFake: ['Date'] })
    install(true)

    preloadError()

    expect(sessionStorage.getItem(KEY)).toBe('1700000000000')
  })

  it('does not reload a second time inside the 10 second cooldown, and leaves the error to the boundary', () => {
    vi.useFakeTimers({ now: 1_700_000_000_000, toFake: ['Date'] })
    install(true)
    preloadError()

    vi.setSystemTime(1_700_000_009_999)
    const event = preloadError()

    expect(reloads).toBe(1)
    expect(event.defaultPrevented).toBe(false)
  })

  it('reloads again when the cooldown has ended', () => {
    vi.useFakeTimers({ now: 1_700_000_000_000, toFake: ['Date'] })
    install(true)
    preloadError()

    vi.setSystemTime(1_700_000_010_000)
    preloadError()

    expect(reloads).toBe(2)
  })

  it('ignores a failed preload while the router is not navigating (a hover on a link)', () => {
    install(false)

    const event = preloadError()

    expect(reloads).toBe(0)
    expect(event.defaultPrevented).toBe(false)
    expect(sessionStorage.getItem(KEY)).toBeNull()
  })

  it('treats a stored value that is not a time as no earlier reload', () => {
    sessionStorage.setItem(KEY, 'not a time')
    install(true)

    preloadError()

    expect(reloads).toBe(1)
  })

  // Without a stored time nothing stops a loop (a file that is really missing fails again after every reload), so a
  // browser that blocks storage never gets a reload. A failure that cannot be made any other way, so it is simulated.
  it('never reloads when storage cannot be read', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new DOMException('blocked', 'SecurityError')
    })
    install(true)

    const event = preloadError()

    expect(reloads).toBe(0)
    expect(event.defaultPrevented).toBe(false)
  })

  it('never reloads when the time of the reload cannot be written', () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('full', 'QuotaExceededError')
    })
    install(true)

    const event = preloadError()

    expect(reloads).toBe(0)
    expect(event.defaultPrevented).toBe(false)
  })

  it('stops listening when it is removed', () => {
    install(true)
    stop?.()

    preloadError()

    expect(reloads).toBe(0)
  })
})
