import { zodResolver } from '@hookform/resolvers/zod'
import { useMutation, useQueryClient, useSuspenseQuery } from '@tanstack/react-query'
import { Link, useNavigate } from '@tanstack/react-router'
import { useState } from 'react'
import { useForm } from 'react-hook-form'

import {
  organizerShowsListOwnShowsQueryKey,
  organizerShowsReadOwnShowQueryKey,
  organizerShowsUpdateOwnShowMutation,
  showsBrowseShowsQueryKey,
  showsReadShowQueryKey,
} from '@/client/@tanstack/react-query.gen'
import type { OrganizerShow } from '@/client/types.gen'
import { ConfirmDialog } from '@/components/confirm-dialog'
import { buttonVariants } from '@/components/ui/button'
import { serverClockOffset } from '@/lib/api'
import { ApiError, type ErrorCode, errorText } from '@/lib/errors'
import { showServerErrors } from '@/lib/form-errors'
import { strings } from '@/strings'

import { PosterSection } from './poster-section'
import { editShowOptions, venueOptions } from './queries'
import { ShowForm } from './show-form'
import { showResolverOptions } from './show-form-errors'
import { editSchema, type ShowValues, toShowPatch, toShowValues } from './show-form-schema'

const text = strings.showForm
const handledCodes: ErrorCode[] = ['VALIDATION_FAILED', 'SHOW_CHANGED', 'SHOW_ALREADY_CANCELLED']

type Opened = { show: OrganizerShow; etag: string }

// One version of the Show in one form. A newer version means a new form (`key`), never new values under typed ones.
function EditForm({ show, etag, onReload }: Opened & { onReload: () => Promise<unknown> }) {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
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
  const path = { showId: show.id }
  const overview = () =>
    void navigate({ to: '/organizer/shows/$showId', params: path, ignoreBlocker: true })
  const save = useMutation({
    ...organizerShowsUpdateOwnShowMutation(),
    meta: { handledCodes },
    onSuccess: (saved) => {
      queryClient.setQueryData(organizerShowsReadOwnShowQueryKey({ path }), saved)
      // Every other copy of this Show (frontend design 3): the edit form's, the tables and the public pages.
      queryClient.removeQueries({ queryKey: editShowOptions(show.id).queryKey })
      void queryClient.invalidateQueries({ queryKey: organizerShowsListOwnShowsQueryKey() })
      void queryClient.invalidateQueries({ queryKey: showsBrowseShowsQueryKey() })
      void queryClient.invalidateQueries({ queryKey: showsReadShowQueryKey({ path }) })
      overview()
    },
    onError: (error) => {
      if (!(error instanceof ApiError)) return
      if (error.code === 'SHOW_CHANGED') setStale(true)
      else if (error.code === 'VALIDATION_FAILED') showServerErrors(form, error)
      else if (error.code === 'SHOW_ALREADY_CANCELLED') {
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
        locked={open}
        pending={save.isPending}
        saved={save.isSuccess}
        submitLabel={text.save}
        onValid={(values) => {
          const body = toShowPatch(initial, values)
          // Nothing changed, so there is nothing that could overwrite anything.
          if (Object.keys(body).length === 0) overview()
          else save.mutate({ path, body, headers: { 'if-match': etag } })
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

export function EditShow({ showId }: { showId: string }) {
  const queryClient = useQueryClient()
  const { data } = useSuspenseQuery(editShowOptions(showId))
  // The version the form was opened on. A re-read in the background does not move it, or a save would overwrite a
  // change the Organizer never saw.
  const [opened, setOpened] = useState(data)
  if (opened.show.status === 'cancelled') {
    return (
      <>
        <p className="type-body-md text-destructive">{text.cancelled}</p>
        <Link
          to="/organizer/shows/$showId"
          params={{ showId }}
          className={buttonVariants({ variant: 'secondary' })}
        >
          {text.back}
        </Link>
      </>
    )
  }
  return (
    <>
      <PosterSection showId={showId} name={opened.show.name} cancelled={false} />
      <EditForm
        key={opened.etag}
        show={opened.show}
        etag={opened.etag}
        onReload={async () => setOpened(await queryClient.fetchQuery(editShowOptions(showId)))}
      />
    </>
  )
}
