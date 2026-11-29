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
import { ApiError, type ErrorCode } from '@/lib/errors'
import { showServerErrors } from '@/lib/form-errors'
import { strings } from '@/strings'

import { venueOptions } from './queries'
import { ShowForm } from './show-form'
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
  return (
    <ShowForm
      form={form}
      venues={venues.data}
      pending={create.isPending}
      saved={create.isSuccess}
      submitLabel={strings.showForm.create}
      onValid={(values) => create.mutate({ body: toShowRequest(values) })}
    />
  )
}
