import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'

import { useEventStream } from '@/lib/use-event-stream'

import { createSeatMapFeed } from './seat-map-feed'
import type { SeatStates } from './seat-state'

// `admitted` comes when the Admin turns the queue on during a sale.
const EVENTS = ['seats', 'resync', 'admitted'] as const

// The seat map's stream (frontend design 6): opened before the full read, so no change falls between the two.
export function useSeatMapStream(
  showId: string,
  seatCount: number,
  onStates: (states: SeatStates) => void,
  onAdmitted: (data: string) => void,
) {
  const queryClient = useQueryClient()
  // One feed per page: the route gives the page the Show's id as its key.
  const [feed] = useState(() => createSeatMapFeed(queryClient, showId, seatCount))
  // The feed outlives a render, so it is given the latest `onStates` after each one.
  useEffect(() => {
    feed.listen(onStates)
  })
  const { paused } = useEventStream({
    url: `/api/v1/shows/${showId}/seat-map/stream`,
    events: EVENTS,
    onOpen: () => void feed.read(),
    onMessage: (event, data) => {
      if (event === 'admitted') onAdmitted(data)
      else feed.receive(event, data)
    },
    // The map is still shown when the stream cannot be opened, only not live.
    onUnreachable: () => void feed.read(),
    closeWhenHidden: true,
  })
  return { paused, read: () => void feed.read() }
}
