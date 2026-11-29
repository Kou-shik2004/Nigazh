import type { UseFormReturn } from 'react-hook-form'

import type { Venue } from '@/client/types.gen'
import { SelectField, TextAreaField, TextField } from '@/components/ui/text-field'
import { strings } from '@/strings'

import { BlocksFields } from './blocks-fields'
import type { ShowValues } from './show-form-schema'

const text = strings.showForm

type Props = { form: UseFormReturn<ShowValues>; venues: Venue[] }

function Group({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <fieldset className="flex flex-col gap-md">
      <legend className="pb-md type-headline-sm">{title}</legend>
      {children}
    </fieldset>
  )
}

function Details({ form, venues }: Props) {
  const { errors } = form.formState
  return (
    <Group title={text.details}>
      <SelectField label={text.venue} error={errors.venueId?.message} {...form.register('venueId')}>
        <option value="">{text.chooseVenue}</option>
        {venues.map((venue) => (
          <option key={venue.id} value={venue.id}>{`${venue.name}, ${venue.city}`}</option>
        ))}
      </SelectField>
      <TextField label={text.name} error={errors.name?.message} {...form.register('name')} />
      <TextField
        label={text.performer}
        error={errors.performer?.message}
        {...form.register('performer')}
      />
      <TextAreaField
        label={text.description}
        error={errors.description?.message}
        {...form.register('description')}
      />
    </Group>
  )
}

function Times({ form }: Props) {
  const { errors } = form.formState
  const time = (name: 'startsAt' | 'bookingOpensAt' | 'bookingClosesAt' | 'refundDeadline') => (
    <TextField
      label={text[name]}
      type="datetime-local"
      error={errors[name]?.message}
      {...form.register(name)}
    />
  )
  return (
    <Group title={text.times}>
      {time('startsAt')}
      {time('bookingOpensAt')}
      {time('bookingClosesAt')}
      <p className="type-body-sm text-muted-foreground">{text.closesHint}</p>
      {time('refundDeadline')}
    </Group>
  )
}

function Booking({ form }: Props) {
  const { errors } = form.formState
  return (
    <Group title={text.booking}>
      <TextField
        label={text.ticketLimit}
        type="number"
        inputMode="numeric"
        error={errors.ticketLimit && text.invalid.ticketLimit}
        {...form.register('ticketLimit', { valueAsNumber: true })}
      />
      <label className="flex min-h-11 items-center gap-md type-body-md">
        <input
          type="checkbox"
          className="size-5 accent-primary"
          {...form.register('queueEnabled')}
        />
        {text.queueEnabled}
      </label>
    </Group>
  )
}

// Every field of the Show form (frontend design 4), for the create and the edit page.
export function ShowFields(props: Props) {
  return (
    <>
      <Details {...props} />
      <Times {...props} />
      <Booking {...props} />
      <BlocksFields form={props.form} />
    </>
  )
}
