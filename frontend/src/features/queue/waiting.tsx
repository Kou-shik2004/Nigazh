import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { useEffect, useState } from 'react'

import { queueJoinQueueMutation } from '@/client/@tanstack/react-query.gen'
import type { QueueEntry } from '@/client/types.gen'
import { Skeleton } from '@/components/ui/skeleton'
import { ApiError } from '@/lib/errors'
import { savePass } from '@/lib/queue-pass'
import { strings } from '@/strings'

import { handledCodes, JoinForm } from './join-form'
import { queueStateOptions } from './queries'
import { useQueueStream } from './use-queue-stream'

const text = strings.queue
const numbers = new Intl.NumberFormat('en-IN')

// `unknown` until the stream answers; `lost` is a place that was there and is gone (the store came back empty), where
// the Buyer joins again while the stream keeps trying.
type Entry = 'unknown' | 'waiting' | 'none' | 'lost' | 'admitted'

// After a turn ends, the server's once-a-second run puts an unpaid Reservation's Buyer back in the queue; the stream
// is opened after it has.
const BACK_IN_QUEUE_MS = 3000

type StreamProps = {
  showId: string
  entry: Entry
  setEntry: (next: (entry: Entry) => Entry) => void
  onJoined: (entry: QueueEntry) => void
}

function PlaceStream({ showId, entry, setEntry, onJoined }: StreamProps) {
  // A stream that stops after it was open asks the join, without a token, whether the place is still there: an account
  // in the queue gets its place back before any check (low-level 2), one that is not is asked for the check.
  const probe = useMutation({
    ...queueJoinQueueMutation(),
    meta: { handledCodes: [...handledCodes, 'RATE_LIMITED', 'SERVICE_BUSY'] },
    onError: (error) => {
      if (error instanceof ApiError && error.code === 'CAPTCHA_FAILED') setEntry(() => 'lost')
    },
  })
  const navigate = useNavigate()
  const { reconnecting } = useQueueStream(showId, {
    onAdmitted: (pass) => {
      savePass(showId, pass)
      setEntry(() => 'admitted')
      void navigate({
        to: '/shows/$showId/seats',
        params: { showId },
        search: { admitted: true },
        replace: true,
      })
    },
    onPlace: () => setEntry(() => 'waiting'),
    onUnreachable: () => setEntry((old) => (old === 'unknown' ? 'none' : old)),
    onClosed: (failures) => {
      // Twice at most while it stays closed: the join has its own rate limit.
      if (entry !== 'waiting' || probe.isPending || (failures !== 1 && failures !== 3)) return
      probe.mutate({ path: { showId } }, { onSuccess: onJoined })
    },
  })
  if (!reconnecting || entry !== 'waiting') return null
  return <output className="block">{text.reconnecting}</output>
}

type Props = { showId: string; beforeOpening: boolean; turnEnded: boolean }

export function Waiting({ showId, beforeOpening, turnEnded }: Props) {
  const queryClient = useQueryClient()
  const { data } = useQuery(queueStateOptions(showId))
  const [entry, setEntry] = useState<Entry>('unknown')
  // A join opens a new stream, so it does not wait out an old one's retry.
  const [stream, setStream] = useState(0)
  const [ready, setReady] = useState(!turnEnded)
  useEffect(() => {
    if (ready) return
    const wait = setTimeout(() => setReady(true), BACK_IN_QUEUE_MS)
    return () => clearTimeout(wait)
  }, [ready])
  const keep = ({ place }: QueueEntry) => {
    queryClient.setQueryData(queueStateOptions(showId).queryKey, { place, paused: false })
    setEntry('waiting')
  }
  const joined = (answer: QueueEntry) => {
    keep(answer)
    setStream((n) => n + 1)
  }
  const place = data?.place ?? null
  return (
    <>
      {turnEnded && (
        <output className="block rounded-md bg-surface-raised p-lg">
          {entry === 'waiting' ? `${text.turnEnded} ${text.backInQueue}` : text.turnEnded}
        </output>
      )}
      {entry === 'unknown' && <Skeleton className="h-14 w-2/3" />}
      {entry === 'admitted' && <output className="block type-headline-md">{text.yourTurn}</output>}
      {entry === 'waiting' && place !== null && (
        <>
          <output className="block type-display-sm">{text.place(numbers.format(place))}</output>
          {/* The place is live: the dot says the page is still listening. */}
          <span aria-hidden="true" className="size-3 animate-pulse rounded-full bg-primary" />
          {beforeOpening && <p>{text.raffle}</p>}
          <p className="rounded-md bg-surface-raised p-lg">{text.keepOpen}</p>
          {data?.paused && <output className="block">{text.paused}</output>}
        </>
      )}
      {ready && entry !== 'none' && (
        <PlaceStream
          key={stream}
          showId={showId}
          entry={entry}
          setEntry={setEntry}
          onJoined={keep}
        />
      )}
      {(entry === 'none' || entry === 'lost') && <JoinForm showId={showId} onJoined={joined} />}
    </>
  )
}
