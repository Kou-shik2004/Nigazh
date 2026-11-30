import type { UseFormReturn } from 'react-hook-form'

import type { Venue } from '@/client/types.gen'
import { FormError } from '@/components/form-error'
import { LeaveGuard } from '@/components/leave-guard'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'

import { ShowFields } from './show-fields'
import type { ShowValues } from './show-form-schema'

type Props = {
  form: UseFormReturn<ShowValues>
  venues: Venue[]
  locked?: boolean
  fixedReason?: string
  pending: boolean
  saved: boolean
  submitLabel: string
  onValid: (values: ShowValues) => void
}

// The Show form's frame, for create and edit: the general error at the top, the question before a typed form is left,
// and one send at a time (frontend design 4, Forms).
export function ShowForm(props: Props) {
  const { form, venues, locked, fixedReason, pending, saved, submitLabel, onValid } = props
  const submit = form.handleSubmit((values) => {
    if (!pending) onValid(values)
  })
  return (
    <form
      noValidate
      onSubmit={(event) => void submit(event)}
      className="flex flex-col gap-xl rounded-lg border border-border bg-surface p-lg lg:p-xl"
    >
      <LeaveGuard when={form.formState.isDirty && !saved} />
      <FormError message={form.formState.errors.root?.message} />
      <ShowFields form={form} venues={venues} locked={locked} fixedReason={fixedReason} />
      <Button type="submit" disabled={pending} focusableWhenDisabled aria-busy={pending}>
        {pending && <Spinner />}
        {submitLabel}
      </Button>
    </form>
  )
}
