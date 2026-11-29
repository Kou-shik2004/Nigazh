import { useMutation } from '@tanstack/react-query'
import { useBlocker } from '@tanstack/react-router'

import { reservationsReleaseReservationMutation } from '@/client/@tanstack/react-query.gen'
import { ConfirmDialog } from '@/components/confirm-dialog'
import { type ErrorCode, errorText } from '@/lib/errors'
import { strings } from '@/strings'

const handledCodes: ErrorCode[] = ['BOOKING_PAUSED', 'SERVICE_BUSY', 'INTERNAL_SERVER_ERROR']

// Leaving checkout while the Reservation runs asks first, and "yes" releases the Seats (frontend design 6). The page's
// own moves (the timer's end, a payment sent) navigate with `ignoreBlocker`.
export function LeaveCheckout({ showId, active }: { showId: string; active: boolean }) {
  const blocker = useBlocker({
    shouldBlockFn: ({ next }) => active && next.pathname !== '/sign-in',
    enableBeforeUnload: () => active,
    withResolver: true,
  })
  const release = useMutation({
    ...reservationsReleaseReservationMutation(),
    meta: { handledCodes },
  })
  const text = strings.checkout.leave
  return (
    <ConfirmDialog
      title={text.title}
      consequence={text.consequence}
      confirm={text.confirm}
      keep={text.stay}
      open={blocker.status === 'blocked'}
      pending={release.isPending}
      error={release.error ? errorText(release.error) : null}
      onOpenChange={(open) => {
        if (open) return
        release.reset()
        blocker.reset?.()
      }}
      onConfirm={() =>
        release.mutate({ path: { showId } }, { onSuccess: () => blocker.proceed?.() })
      }
    />
  )
}
