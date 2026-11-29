import { useSyncExternalStore } from 'react'

import { serverClockOffset } from '@/lib/api'

// A countdown to a moment of the server's clock (frontend design 6, timers; standard 11, F43): what is left is worked
// out again from the deadline each time, never counted down, so a sleeping tab or a far-off device clock cannot drift it.

function secondsUntil(deadline: number): number {
  return Math.max(0, Math.ceil((deadline - Date.now() - serverClockOffset()) / 1000))
}

// Read four times a second, so the number shown is at most a quarter of a second late; React draws again only when it
// changes.
function everyTick(notify: () => void) {
  const timer = setInterval(notify, 250)
  return () => clearInterval(timer)
}

function never() {
  return () => undefined
}

// Whole seconds left until `deadline` (milliseconds, server time); 0 once it has passed, or with no deadline.
export function useSecondsLeft(deadline: number | null): number {
  return useSyncExternalStore(deadline === null ? never : everyTick, () =>
    deadline === null ? 0 : secondsUntil(deadline),
  )
}

// The server's time now, to the whole second, so a page redraws once a second at most.
export function useServerNow(): number {
  return useSyncExternalStore(
    everyTick,
    () => Math.floor((Date.now() + serverClockOffset()) / 1000) * 1000,
  )
}
