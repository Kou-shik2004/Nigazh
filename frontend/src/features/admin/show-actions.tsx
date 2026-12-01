import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'

import {
  adminShowsCancelAnyShowMutation,
  adminShowsListAnyShowsQueryKey,
  showsBrowseShowsQueryKey,
  showsReadShowQueryKey,
} from '@/client/@tanstack/react-query.gen'
import { adminShowsUpdateAnyShow } from '@/client/sdk.gen'
import type { AdminShow } from '@/client/types.gen'
import { ConfirmDialog } from '@/components/confirm-dialog'
import { FormError } from '@/components/form-error'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'
import { adminShowOptions } from '@/lib/admin-show'
import { serverClockOffset } from '@/lib/api'
import { ApiError, type ErrorCode, errorText } from '@/lib/errors'
import { strings } from '@/strings'

import { afterAction } from './queries'

const text = strings.admin.shows
const dialog = strings.organizerShows

// The refusals said in place; any other failure is the global toast's (frontend design 3).
const cancelRefusals: ErrorCode[] = ['SHOW_ALREADY_CANCELLED', 'SHOW_NOT_FOUND', 'RATE_LIMITED']
const queueRefusals: ErrorCode[] = [
  'SALE_NOT_LIVE',
  'BOOKING_CLOSED',
  'SHOW_CANCELLED',
  'SHOW_CHANGED',
  'RATE_LIMITED',
]

function refusal(error: unknown, codes: ErrorCode[]): string | undefined {
  if (error instanceof ApiError && codes.some((code) => code === error.code))
    return errorText(error)
  return undefined
}

// The changed Show shows at once, then it is read again; every other copy of it is old. A change that answers with the
// new `ETag` writes both together: a form that opens between the two never holds a new Show with an old `ETag`.
function useShowChanged(showId: string) {
  const queryClient = useQueryClient()
  const { queryKey } = adminShowOptions(showId)
  return (show?: AdminShow, etag?: string) => {
    if (show) {
      queryClient.setQueryData(queryKey, (old) => old && { show, etag: etag ?? old.etag })
    }
    void queryClient.invalidateQueries({ queryKey })
    afterAction(queryClient, adminShowsListAnyShowsQueryKey())
    void queryClient.invalidateQueries({ queryKey: showsBrowseShowsQueryKey() })
    void queryClient.invalidateQueries({ queryKey: showsReadShowQueryKey({ path: { showId } }) })
  }
}

export function AdminCancel({ show }: { show: AdminShow }) {
  const [open, setOpen] = useState(false)
  const changed = useShowChanged(show.id)
  const cancel = useMutation({
    ...adminShowsCancelAnyShowMutation(),
    meta: { handledCodes: cancelRefusals },
    onSuccess: (cancelled) => {
      setOpen(false)
      changed(cancelled)
    },
  })

  // A cancelled Show has no button; the dialog stays while a refusal is still being read in it.
  if (show.status === 'cancelled' && !open) return null
  return (
    <ConfirmDialog
      trigger={dialog.cancel}
      title={dialog.cancelTitle}
      consequence={text.cancelConsequence}
      confirm={dialog.cancelConfirm}
      keep={dialog.keep}
      open={open}
      pending={cancel.isPending}
      error={refusal(cancel.error, cancelRefusals) ?? null}
      onOpenChange={(next) => {
        setOpen(next)
        if (next) return
        // A refusal means the page's copy was old, so the Show is read again.
        if (cancel.error) changed()
        cancel.reset()
      }}
      onConfirm={() => cancel.mutate({ path: { showId: show.id } })}
    />
  )
}

// The surprise rush (3.8): offered only while the sale runs, by the server's clock when the page opened. The server
// decides again when it is sent. Nothing is lost by it, so it asks no question first (frontend design 4).
export function QueueSwitch({ show, etag }: { show: AdminShow; etag: string }) {
  const changed = useShowChanged(show.id)
  const [live] = useState(() => {
    const now = Date.now() + serverClockOffset()
    return Date.parse(show.bookingOpensAt) <= now && now < Date.parse(show.bookingClosesAt)
  })
  const turnOn = useMutation({
    mutationFn: async () => {
      const { data, response } = await adminShowsUpdateAnyShow({
        path: { showId: show.id },
        body: { queueEnabled: true },
        headers: { 'if-match': etag },
        throwOnError: true,
      })
      return { data, etag: response.headers.get('ETag') ?? undefined }
    },
    meta: { handledCodes: queueRefusals },
    onSuccess: (updated) => changed(updated.data, updated.etag),
    onError: () => changed(),
  })

  if (show.queueEnabled) return <p className="type-body-md">{text.queueIsOn}</p>
  if (show.status === 'cancelled' || !live) return null
  return (
    <div className="flex flex-col items-start gap-sm">
      <Button
        variant="secondary"
        disabled={turnOn.isPending}
        focusableWhenDisabled
        aria-busy={turnOn.isPending}
        onClick={() => turnOn.mutate()}
      >
        {turnOn.isPending && <Spinner />}
        {text.turnQueueOn}
      </Button>
      <FormError message={refusal(turnOn.error, queueRefusals)} />
    </div>
  )
}
