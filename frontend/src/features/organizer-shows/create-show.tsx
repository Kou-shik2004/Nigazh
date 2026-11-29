import { zodResolver } from '@hookform/resolvers/zod'
import { useMutation, useQueryClient, useSuspenseQuery } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { useForm } from 'react-hook-form'

import {
  organizerShowsCreateShowMutation,
  organizerShowsListOwnShowsQueryKey,
  organizerShowsReadOwnShowQueryKey,
  showsBrowseShowsQueryKey,
} from '@/client/@tanstack/react-query.gen'
import { FormError } from '@/components/form-error'
import { LeaveGuard } from '@/components/leave-guard'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'
import { ApiError, type ErrorCode } from '@/lib/errors'
import { showServerErrors } from '@/lib/form-errors'
import { strings } from '@/strings'

import { venueOptions } from './queries'
import { ShowFields } from './show-fields'
import { showResolverOptions } from './show-form-errors'
import { newShowValues, showSchema, type ShowValues, toShowRequest } from './show-form-schema'

const handledCodes: ErrorCode[] = ['VALIDATION_FAILED']

export function CreateShow() {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const { data: venues } = useSuspenseQuery(venueOptions())
  const form = useForm<ShowValues>({
    resolver: zodResolver(showSchema, showResolverOptions),
    mode: 'onBlur',
    defaultValues: newShowValues(),
  })
  const create = useMutation({
    ...organizerShowsCreateShowMutation(),
    meta: { handledCodes },
    onSuccess: (show) => {
      const path = { showId: show.id }
      queryClient.setQueryData(organizerShowsReadOwnShowQueryKey({ path }), show)
      // The Organizer's table and the public list now hold one more Show (frontend design 3).
      void queryClient.invalidateQueries({ queryKey: organizerShowsListOwnShowsQueryKey() })
      void queryClient.invalidateQueries({ queryKey: showsBrowseShowsQueryKey() })
      // The form is still "typed in" at this moment, and what it holds is saved: nothing to ask about.
      void navigate({ to: '/organizer/shows/$showId', params: path, ignoreBlocker: true })
    },
    onError: (error) => {
      if (error instanceof ApiError && handledCodes.some((code) => code === error.code)) {
        showServerErrors(form, error)
      }
    },
  })
  const submit = form.handleSubmit((values) => {
    if (create.isPending) return
    create.mutate({ body: toShowRequest(values) })
  })

  return (
    <form
      noValidate
      onSubmit={(event) => void submit(event)}
      className="flex max-w-prose flex-col gap-xl"
    >
      <LeaveGuard when={form.formState.isDirty && !create.isSuccess} />
      <FormError message={form.formState.errors.root?.message} />
      <ShowFields form={form} venues={venues.data} />
      <Button
        type="submit"
        disabled={create.isPending}
        focusableWhenDisabled
        aria-busy={create.isPending}
      >
        {create.isPending && <Spinner />}
        {strings.showForm.create}
      </Button>
    </form>
  )
}
