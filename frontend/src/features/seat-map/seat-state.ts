import type { SeatMap } from '@/client/types.gen'

// The Seats' states as the browser keeps them (frontend design 5): one byte per Seat, by its index (low-level 2), and
// the moment each Reservation ends.
const seat = { available: 0, reserved: 1, booked: 2 } as const

export type SeatStates = {
  version: number
  state: Uint8Array
  reservedEnds: Map<number, number>
}

export function toSeatStates(map: SeatMap, count: number): SeatStates {
  const state = new Uint8Array(count)
  const reservedEnds = new Map<number, number>()
  for (const { index, endsAt } of map.reservedSeats) {
    state[index] = seat.reserved
    reservedEnds.set(index, Date.parse(endsAt))
  }
  for (const index of map.bookedSeats) state[index] = seat.booked
  return { version: map.version, state, reservedEnds }
}

// One `seats` message of the stream (low-level 9): Seats by index, with the version one higher than the last.
export type SeatChanges = {
  v: number
  reserved: [index: number, endsAt: number][]
  available: number[]
  booked: number[]
}

// A new copy with the changes (frontend design 5): the cache's value is never changed in place.
export function applySeats(states: SeatStates, changes: SeatChanges): SeatStates {
  const state = new Uint8Array(states.state)
  const reservedEnds = new Map(states.reservedEnds)
  for (const [index, endsAt] of changes.reserved) {
    state[index] = seat.reserved
    reservedEnds.set(index, endsAt)
  }
  for (const index of changes.available) {
    state[index] = seat.available
    reservedEnds.delete(index)
  }
  for (const index of changes.booked) {
    state[index] = seat.booked
    reservedEnds.delete(index)
  }
  return { version: changes.v, state, reservedEnds }
}

// Free to pick at `now` (server time): a reserved Seat frees itself at its end time, with no message (3.2).
export function isFree(states: SeatStates, index: number, now: number): boolean {
  const state = states.state[index]
  if (state === seat.reserved) return (states.reservedEnds.get(index) ?? 0) <= now
  return state === seat.available
}

export function freeCount(states: SeatStates, first: number, count: number, now: number): number {
  let free = 0
  for (let index = first; index < first + count; index++) {
    if (isFree(states, index, now)) free++
  }
  return free
}

// The earliest Reservation end still ahead, when the map next changes by itself; `null` when none is.
export function nextEnd(states: SeatStates, now: number): number | null {
  let next: number | null = null
  for (const end of states.reservedEnds.values()) {
    if (end > now && (next === null || end < next)) next = end
  }
  return next
}
