import { useEffect, useEffectEvent, useState } from 'react'

import { refreshSessionCookie } from './api'

// One `EventSource` per stream, owned by an effect (frontend design 6, "How a stream is applied"). The browser
// reconnects by itself; this steps in only when the stream is closed for good (a non-200 answer such as 401).

const HIDDEN_CLOSE_MS = 30_000
const PAUSED_AFTER = 3
const LONGEST_WAIT_MS = 30_000

// A random 1 to 5 s, so that many browsers do not come back at once; doubled for each failure past the third.
function waitFor(failures: number): number {
  const base = 1000 + Math.random() * 4000
  return Math.min(base * 2 ** Math.max(0, failures - PAUSED_AFTER), LONGEST_WAIT_MS)
}

type Options = {
  url: string
  // The named events to hear.
  events: readonly string[]
  // The first connect and every reconnect: the place to read the full state again.
  onOpen: () => void
  onMessage: (event: string, data: string) => void
  // The stream was closed for good without ever opening.
  onUnreachable?: () => void
  // The stream was closed for good; `failures` counts the closes since it was last open.
  onClosed?: (failures: number) => void
  // Close after the tab has been hidden for 30 s and open again when it is visible. Never for the queue (3.8).
  closeWhenHidden: boolean
}

export function useEventStream({ url, events, closeWhenHidden, ...handlers }: Options) {
  const [paused, setPaused] = useState(false)
  // Open now: for a live dot.
  const [live, setLive] = useState(false)
  const opened = useEffectEvent(() => handlers.onOpen())
  const message = useEffectEvent((event: string, data: string) => handlers.onMessage(event, data))
  const unreachable = useEffectEvent(() => handlers.onUnreachable?.())
  const closed = useEffectEvent((failures: number) => handlers.onClosed?.(failures))
  const names = events.join(' ')

  useEffect(() => {
    let source: EventSource | null = null
    let failures = 0
    let everOpen = false
    let retry: ReturnType<typeof setTimeout> | undefined
    let hidden: ReturnType<typeof setTimeout> | undefined
    // Closed because the tab was hidden. A wait to reopen is left alone otherwise.
    let asleep = false
    // Each close starts a new turn, so a reopen that was already waiting does nothing.
    let turn = 0

    function close() {
      turn++
      clearTimeout(retry)
      source?.close()
      source = null
    }

    function open() {
      close()
      const next = new EventSource(url)
      source = next
      next.addEventListener('open', () => {
        failures = 0
        everOpen = true
        setPaused(false)
        setLive(true)
        opened()
      })
      for (const name of names.split(' ')) {
        next.addEventListener(name, (event: MessageEvent<string>) => message(name, event.data))
      }
      next.addEventListener('error', () => {
        setLive(false)
        // Still connecting: the browser tries again after the server's `retry`.
        if (next.readyState !== EventSource.CLOSED) return
        failures++
        if (!everOpen && failures === 1) unreachable()
        closed(failures)
        if (failures >= PAUSED_AFTER) setPaused(true)
        void reopen(waitFor(failures))
      })
    }

    async function reopen(wait: number) {
      close()
      const mine = turn
      await new Promise((resolve) => {
        retry = setTimeout(resolve, wait)
      })
      // Clerk renews its cookie, which is how the stream signs in. Without a new one the open fails and waits again.
      await refreshSessionCookie().catch(() => undefined)
      if (mine === turn) open()
    }

    function visibility() {
      clearTimeout(hidden)
      if (document.visibilityState === 'hidden') {
        hidden = setTimeout(() => {
          asleep = true
          setLive(false)
          close()
        }, HIDDEN_CLOSE_MS)
      } else if (asleep) {
        asleep = false
        open()
      }
    }

    open()
    if (closeWhenHidden) document.addEventListener('visibilitychange', visibility)
    return () => {
      document.removeEventListener('visibilitychange', visibility)
      clearTimeout(hidden)
      close()
      setPaused(false)
      setLive(false)
    }
  }, [url, names, closeWhenHidden])

  return { paused, live }
}
