import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'

import { queueJoinQueueMutation } from '@/client/@tanstack/react-query.gen'
import type { QueueEntry } from '@/client/types.gen'
import { FormError } from '@/components/form-error'
import { Turnstile } from '@/components/turnstile'
import { Button } from '@/components/ui/button'
import { ApiError, errorText, type ErrorCode } from '@/lib/errors'
import { strings } from '@/strings'

// Said under the button, not in a toast (frontend design 4).
export const handledCodes: ErrorCode[] = [
  'CAPTCHA_FAILED',
  'SHOW_CANCELLED',
  'QUEUE_NOT_ENABLED',
  'QUEUE_NOT_OPEN',
  'BOOKING_CLOSED',
  'DEVICE_LIMIT_REACHED',
  'TICKET_LIMIT_EXCEEDED',
  'BOOKING_PAUSED',
]

export function refusal(error: unknown): string | undefined {
  if (!(error instanceof ApiError)) return undefined
  // The join's own meaning of this code: the account already has all it may buy.
  if (error.code === 'TICKET_LIMIT_EXCEEDED') return strings.queue.ticketLimit
  return errorText(error)
}

export function JoinForm({
  showId,
  onJoined,
}: {
  showId: string
  onJoined: (entry: QueueEntry) => void
}) {
  const [token, setToken] = useState<string | null>(null)
  // A Turnstile token works once: each refusal starts a new widget.
  const [widget, setWidget] = useState(0)
  const join = useMutation({
    ...queueJoinQueueMutation(),
    meta: { handledCodes },
    onError: () => {
      setToken(null)
      setWidget((n) => n + 1)
    },
  })
  const send = () => {
    if (join.isPending || token === null) return
    join.mutate({ path: { showId }, headers: { 'Captcha-Token': token } }, { onSuccess: onJoined })
  }
  return (
    <div className="flex flex-col items-center gap-md">
      <Turnstile key={widget} action="queue_join" onToken={setToken} />
      <Button size="lg" disabled={token === null || join.isPending} onClick={send}>
        {strings.showPage.joinQueue}
      </Button>
      <FormError message={refusal(join.error)} />
    </div>
  )
}
