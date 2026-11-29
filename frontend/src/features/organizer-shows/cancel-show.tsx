import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'

import {
  organizerShowsCancelOwnShowMutation,
  organizerShowsListOwnShowsQueryKey,
  organizerShowsReadOwnShowQueryKey,
  showsBrowseShowsQueryKey,
  showsReadShowQueryKey,
} from '@/client/@tanstack/react-query.gen'
import { ConfirmDialog } from '@/components/confirm-dialog'
import { ApiError, type ErrorCode, errorText } from '@/lib/errors'
import { strings } from '@/strings'

const text = strings.organizerShows

// The refusals said inside the dialog; any other failure is the global toast's (frontend design 3).
const refusals: ErrorCode[] = ['SHOW_ALREADY_CANCELLED', 'SHOW_NOT_FOUND', 'RATE_LIMITED']

export function CancelShow({ showId, cancelled }: { showId: string; cancelled: boolean }) {
  const queryClient = useQueryClient()
  const [open, setOpen] = useState(false)
  const key = organizerShowsReadOwnShowQueryKey({ path: { showId } })
  const cancel = useMutation({
    ...organizerShowsCancelOwnShowMutation(),
    meta: { handledCodes: refusals },
    onSuccess: (show) => {
      setOpen(false)
      queryClient.setQueryData(key, show)
      // Every other copy of this Show: the Organizer's table, the public list and the public page (frontend design 3).
      void queryClient.invalidateQueries({ queryKey: organizerShowsListOwnShowsQueryKey() })
      void queryClient.invalidateQueries({ queryKey: showsBrowseShowsQueryKey() })
      void queryClient.invalidateQueries({ queryKey: showsReadShowQueryKey({ path: { showId } }) })
    },
  })
  const failure = cancel.error
  const refused = failure instanceof ApiError && refusals.some((code) => code === failure.code)

  // A cancelled Show has no button; the dialog stays while a refusal is still being read in it.
  if (cancelled && !open) return null
  return (
    <ConfirmDialog
      trigger={text.cancel}
      title={text.cancelTitle}
      consequence={text.cancelConsequence}
      confirm={text.cancelConfirm}
      keep={text.keep}
      open={open}
      pending={cancel.isPending}
      error={refused ? errorText(failure) : null}
      onOpenChange={(next) => {
        setOpen(next)
        if (next) return
        // A refusal means the page's copy was old, so the Show is read again.
        if (cancel.error) void queryClient.invalidateQueries({ queryKey: key })
        cancel.reset()
      }}
      onConfirm={() => cancel.mutate({ path: { showId } })}
    />
  )
}
