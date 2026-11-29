import { zodResolver } from '@hookform/resolvers/zod'
import { useMutation, useSuspenseQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useForm } from 'react-hook-form'

import type { ShowPatch } from '@/client/types.gen'
import { ConfirmDialog } from '@/components/confirm-dialog'
import { serverClockOffset } from '@/lib/api'
import { ApiError, type ErrorCode, errorText } from '@/lib/errors'
import { showServerErrors } from '@/lib/form-errors'
import { strings } from '@/strings'

import { venueOptions } from './queries'
import { ShowForm } from './show-form'
import { showResolverOptions } from './show-form-errors'
import {
  editSchema,
  type ShowValues,
  type StoredShow,
  toShowPatch,
  toShowValues,
} from './show-form-schema'

const text = strings.showForm
// Said on the form; `ORGANIZER_NOT_DELETED` can only answer the Admin's save.
const rootCodes: ErrorCode[] = ['SHOW_ALREADY_CANCELLED', 'SHOW_CANCELLED', 'ORGANIZER_NOT_DELETED']
const handledCodes: ErrorCode[] = ['VALIDATION_FAILED', 'SHOW_CHANGED', ...rootCodes]

type Props<Saved> = {
  show: StoredShow
  // Fields shown but never editable: after booking opens, or all but text, date and time for the Admin.
  fixed?: boolean
  fixedReason?: string
  save: (body: ShowPatch) => Promise<Saved>
  onSaved: (saved: Saved) => unknown
  onUnchanged: () => void
  onReload: () => Promise<unknown>
}

// One version of the Show in one form. A newer version means a new form (`key`), never new values under typed ones.
export function EditForm<Saved>(props: Props<Saved>) {
  const { show, fixed, fixedReason, save: send, onSaved, onUnchanged, onReload } = props
  const { data: venues } = useSuspenseQuery(venueOptions())
  // Fixed when the form opens: what was stored then, and whether booking had opened by the server's clock. The server
  // decides again when it is sent.
  const [initial] = useState(() => toShowValues(show))
  const [open] = useState(() => Date.parse(show.bookingOpensAt) <= Date.now() + serverClockOffset())
  const [stale, setStale] = useState(false)
  const form = useForm<ShowValues>({
    resolver: zodResolver(editSchema(initial, open), showResolverOptions),
    mode: 'onBlur',
    defaultValues: initial,
  })
  const save = useMutation({
    mutationFn: send,
    meta: { handledCodes },
    onSuccess: onSaved,
    onError: (error) => {
      if (!(error instanceof ApiError)) return
      if (error.code === 'SHOW_CHANGED') setStale(true)
      else if (error.code === 'VALIDATION_FAILED') showServerErrors(form, error)
      else if (rootCodes.some((code) => code === error.code)) {
        form.setError('root', { message: errorText(error) })
      }
    },
  })
  const reload = useMutation({ mutationFn: onReload })

  return (
    <>
      <ShowForm
        form={form}
        venues={venues.data}
        locked={fixed ?? open}
        fixedReason={fixedReason}
        pending={save.isPending}
        saved={save.isSuccess}
        submitLabel={text.save}
        onValid={(values) => {
          const body = toShowPatch(initial, values)
          // Nothing changed, so there is nothing that could overwrite anything.
          if (Object.keys(body).length === 0) onUnchanged()
          else save.mutate(body)
        }}
      />
      <ConfirmDialog
        title={text.changedTitle}
        consequence={text.changedText}
        confirm={text.reload}
        keep={text.keepTyping}
        open={stale}
        pending={reload.isPending}
        error={reload.error ? errorText(reload.error) : null}
        onOpenChange={setStale}
        onConfirm={() => reload.mutate()}
      />
    </>
  )
}
