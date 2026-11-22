import { useSyncExternalStore } from 'react'

import type { FullPageFailure } from '@/lib/failure'

// The full-page failure that came from somewhere a route's error boundary cannot see, a mutation (frontend design 3, E3:
// `SERVICE_UNAVAILABLE` "hands over to the back soon page", and a suspended account is shown whatever the person was
// doing). The root layout shows it in place of the page; the router clears it on the next navigation. A value outside
// React, read with `useSyncExternalStore`: a library for one value would cost more than it holds.
let current: FullPageFailure | null = null
const watchers = new Set<() => void>()

function subscribe(notify: () => void) {
  watchers.add(notify)
  return () => {
    watchers.delete(notify)
  }
}

export function showFullPage(failure: FullPageFailure): void {
  current = failure
  watchers.forEach((notify) => notify())
}

export function clearFullPage(): void {
  if (current === null) return
  current = null
  watchers.forEach((notify) => notify())
}

export function useFullPage(): FullPageFailure | null {
  return useSyncExternalStore(subscribe, () => current)
}
