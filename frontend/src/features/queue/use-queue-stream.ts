import { useQueryClient } from '@tanstack/react-query'
import { z } from 'zod'

import { serverClockOffset } from '@/lib/api'
import { parsePass, type QueuePass } from '@/lib/queue-pass'
import { useEventStream } from '@/lib/use-event-stream'

import { queueStateOptions, type QueueState } from './queries'

const EVENTS = ['place', 'admitted', 'paused', 'resumed'] as const

const placeMessage = z.object({ place: z.int().min(1) })

type Options = {
  onPlace: () => void
  // Let in. A pass that has already ended is not reported.
  onAdmitted: (pass: QueuePass) => void
  // Closed for good without ever opening: the account is not in this queue.
  onUnreachable: () => void
  onClosed: (failures: number) => void
}

// The queue stream (frontend design 6): the server sends the current state on every open, then each change. Never
// closed for a hidden tab, which would start the 2-minute grace that loses the place (3.8).
export function useQueueStream(
  showId: string,
  { onPlace, onAdmitted, onUnreachable, onClosed }: Options,
) {
  const queryClient = useQueryClient()
  const update = (change: Partial<QueueState>) =>
    queryClient.setQueryData(queueStateOptions(showId).queryKey, (old) => ({
      place: null,
      paused: false,
      ...old,
      ...change,
    }))
  const { paused } = useEventStream({
    url: `/api/v1/shows/${showId}/queue-entries/me/stream`,
    events: EVENTS,
    // A pause that is still on is sent again after this, so a missed `resumed` cannot stay.
    onOpen: () => update({ paused: false }),
    onMessage: (event, data) => {
      if (event === 'place') {
        update(placeMessage.parse(JSON.parse(data)))
        onPlace()
        return
      }
      if (event === 'admitted') {
        const pass = parsePass(data)
        if (pass.passEndsAt > Date.now() + serverClockOffset()) onAdmitted(pass)
        return
      }
      update({ paused: event === 'paused' })
    },
    onUnreachable,
    onClosed,
    closeWhenHidden: false,
  })
  return { reconnecting: paused }
}
