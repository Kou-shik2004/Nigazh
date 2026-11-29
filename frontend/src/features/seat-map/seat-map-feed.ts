import type { QueryClient } from '@tanstack/react-query'
import { z } from 'zod'

import { seatMapOptions } from './queries'
import { applySeats, type SeatChanges, type SeatStates } from './seat-state'

// Keeps the cached seat map current (frontend design 6): the full read and the stream's messages, in version order.

const seats = z.array(z.int().min(0))
const changes = z.object({
  v: z.int(),
  reserved: z.array(z.tuple([z.int().min(0), z.int()])),
  available: seats,
  booked: seats,
})

function parse(data: string): SeatChanges | null {
  try {
    return changes.safeParse(JSON.parse(data)).data ?? null
  } catch {
    return null
  }
}

export function createSeatMapFeed(queryClient: QueryClient, showId: string, seatCount: number) {
  // Called with every new state of the map, from a read or a message.
  let onStates: (states: SeatStates) => void = () => undefined
  const options = seatMapOptions(showId, seatCount)
  // The version the cache holds; `null` until a read has answered.
  let last: number | null = null
  // The last message's version, to see one that goes back (a store restart).
  let seen: number | null = null
  // Messages that arrive during a read wait for it; `null` when none is running.
  let held: SeatChanges[] | null = null
  let again = false

  async function read(): Promise<void> {
    if (held) {
      // A reconnect or a gap during a read: what that read saw may be too old.
      again = true
      return
    }
    held = []
    try {
      const states = await queryClient.fetchQuery(options)
      const waiting: SeatChanges[] = held
      held = null
      if (again) {
        again = false
        await read()
        return
      }
      last = states.version
      onStates(states)
      for (const message of waiting) apply(message)
    } catch {
      // The query holds the error and the page offers "Try again"; the next message or reconnect reads too.
      held = null
      again = false
      last = null
    }
  }

  function apply(message: SeatChanges) {
    if (held) {
      held.push(message)
      return
    }
    const wentBack = seen !== null && message.v < seen
    seen = message.v
    if (last === null || wentBack) {
      void read()
    } else if (message.v === last + 1) {
      const states = queryClient.setQueryData(
        options.queryKey,
        (old) => old && applySeats(old, message),
      )
      last = message.v
      if (states) onStates(states)
    } else if (message.v > last) {
      void read()
    }
  }

  return {
    read,
    listen: (listener: (states: SeatStates) => void) => {
      onStates = listener
    },
    // One event of the stream: `seats` or `resync`.
    receive: (event: string, data: string) => {
      const message = event === 'seats' ? parse(data) : null
      if (message) apply(message)
      // `resync`, or a message this page cannot read.
      else void read()
    },
  }
}
