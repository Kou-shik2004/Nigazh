import { zodResolver } from '@hookform/resolvers/zod'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useForm } from 'react-hook-form'
import { z } from 'zod'

import {
  organizersApplyMutation,
  organizersReadProfileQueryKey,
} from '@/client/@tanstack/react-query.gen'
import type { OrganizerProfile, ProfileRequest } from '@/client/types.gen'
import { zProfileRequest } from '@/client/zod.gen'
import { FormError } from '@/components/form-error'
import { LeaveGuard } from '@/components/leave-guard'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'
import { TextAreaField, TextField } from '@/components/ui/text-field'
import { ApiError, type ErrorCode } from '@/lib/errors'
import { showServerErrors } from '@/lib/form-errors'
import { meOptions } from '@/lib/me'
import { strings } from '@/strings'

// The request's own schema, with its limits from the server (frontend design 4, Forms). The one change is for the
// page: a website left empty is allowed, and is sent as `null`.
const schema = zProfileRequest.extend({
  website: zProfileRequest.shape.website.unwrap().unwrap().or(z.literal('')),
}) satisfies z.ZodType<ProfileRequest>
type Values = z.input<typeof schema>

const handledCodes: ErrorCode[] = ['VALIDATION_FAILED', 'ACCOUNT_HAS_PAYMENTS']

const { fields, invalid } = strings.organizerApply

function isField(name: unknown): name is keyof typeof invalid {
  return typeof name === 'string' && Object.hasOwn(invalid, name)
}

// The app's first form, and the pattern for the next ones: checked when a field is left, then as it is typed once sent;
// the button is busy and sends once; a refusal is shown on the form, not in a toast.
export function ApplyForm({ profile }: { profile?: OrganizerProfile }) {
  const queryClient = useQueryClient()
  const form = useForm<Values>({
    resolver: zodResolver(schema, {
      error: (issue) => {
        const name = issue.path?.[0]
        return isField(name) ? invalid[name] : undefined
      },
    }),
    mode: 'onBlur',
    defaultValues: {
      organizationName: profile?.organizationName ?? '',
      phone: profile?.phone ?? '',
      website: profile?.website ?? '',
      about: profile?.about ?? '',
    },
  })
  const apply = useMutation({
    ...organizersApplyMutation(),
    meta: { handledCodes },
    // The role and the profile's status changed: `/me` is read again (frontend design 3).
    onSuccess: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: meOptions().queryKey }),
        queryClient.invalidateQueries({ queryKey: organizersReadProfileQueryKey() }),
      ]),
    onError: (error) => {
      if (error instanceof ApiError && handledCodes.some((code) => code === error.code)) {
        showServerErrors(form, error)
      }
    },
  })
  const { errors } = form.formState
  // Not once it has been sent: the page then moves on by itself.
  const unsent = form.formState.isDirty && !apply.isSuccess
  const submit = form.handleSubmit((values) => {
    if (apply.isPending) return
    apply.mutate({ body: { ...values, website: values.website || null } })
  })

  return (
    <form noValidate onSubmit={(event) => void submit(event)} className="flex flex-col gap-lg">
      <LeaveGuard when={unsent} />
      <FormError message={errors.root?.message} />
      <TextField
        label={fields.organizationName}
        autoComplete="organization"
        error={errors.organizationName?.message}
        {...form.register('organizationName')}
      />
      <TextField
        label={fields.phone}
        type="tel"
        autoComplete="tel"
        error={errors.phone?.message}
        {...form.register('phone')}
      />
      <TextField
        label={fields.website}
        type="url"
        autoComplete="url"
        error={errors.website?.message}
        {...form.register('website')}
      />
      <TextAreaField
        label={fields.about}
        error={errors.about?.message}
        {...form.register('about')}
      />
      <Button
        type="submit"
        disabled={apply.isPending}
        focusableWhenDisabled
        aria-busy={apply.isPending}
      >
        {apply.isPending && <Spinner />}
        {strings.organizerApply.send}
      </Button>
    </form>
  )
}
