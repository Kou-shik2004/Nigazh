import { useRef } from 'react'
import { useFieldArray, type UseFormReturn, useWatch } from 'react-hook-form'

import { FormError } from '@/components/form-error'
import { Button } from '@/components/ui/button'
import { TextField } from '@/components/ui/text-field'
import { seatCount } from '@/lib/seat-layout'
import { strings } from '@/strings'

import { LayoutPreview } from './layout-preview'
import { MAX_BLOCKS, newBlock, SEAT_CAP, type ShowValues } from './show-form-schema'

const text = strings.showForm
const count = new Intl.NumberFormat('en-IN')

type Form = UseFormReturn<ShowValues>

function SeatTotal({ form }: { form: Form }) {
  const blocks = useWatch({ control: form.control, name: 'blocks' })
  // An empty number field is `NaN` while it is typed: it counts as no Seats.
  const seats = seatCount(
    blocks.map((b) => ({ rowCount: b.rowCount || 0, seatsPerRow: b.seatsPerRow || 0 })),
  )
  return (
    <>
      <output className={seats > SEAT_CAP ? 'type-body-md text-destructive' : 'type-body-md'}>
        {`${text.seatTotal} ${count.format(seats)} ${text.seatCap}`}
      </output>
      <LayoutPreview blocks={blocks} />
    </>
  )
}

type BlockProps = {
  form: Form
  position: number
  last: number
  onMove: (to: number) => void
  onRemove: () => void
}

function BlockFields({ form, position, last, onMove, onRemove }: BlockProps) {
  const errors = form.formState.errors.blocks?.[position]
  const number = position + 1
  const action = (label: string, off: boolean, act: () => void) => (
    <Button
      variant="secondary"
      aria-label={text.ofBlock(label, number)}
      disabled={off}
      focusableWhenDisabled
      onClick={act}
    >
      {label}
    </Button>
  )
  return (
    <fieldset className="flex flex-col gap-md rounded-md border border-border p-md">
      <legend className="type-label-lg">{`${text.block} ${number}`}</legend>
      <TextField
        label={text.blockName}
        error={errors?.name && text.invalid.blockName}
        {...form.register(`blocks.${position}.name`)}
      />
      <div className="grid gap-md lg:grid-cols-3">
        <TextField
          label={text.rowCount}
          type="number"
          inputMode="numeric"
          error={errors?.rowCount && text.invalid.rowCount}
          {...form.register(`blocks.${position}.rowCount`, { valueAsNumber: true })}
        />
        <TextField
          label={text.seatsPerRow}
          type="number"
          inputMode="numeric"
          error={errors?.seatsPerRow && text.invalid.seatsPerRow}
          {...form.register(`blocks.${position}.seatsPerRow`, { valueAsNumber: true })}
        />
        <TextField
          label={text.price}
          inputMode="decimal"
          error={errors?.price && text.invalid.price}
          {...form.register(`blocks.${position}.price`)}
        />
      </div>
      <div className="flex flex-wrap gap-sm">
        {action(text.moveUp, position === 0, () => onMove(position - 1))}
        {action(text.moveDown, position === last, () => onMove(position + 1))}
        {action(text.remove, last === 0, onRemove)}
      </div>
    </fieldset>
  )
}

// The Blocks, added, removed and reordered with buttons, so nothing needs a drag (WCAG 2.5.7).
export function BlocksFields({ form }: { form: Form }) {
  const { fields, append, remove, move } = useFieldArray({ control: form.control, name: 'blocks' })
  const addButton = useRef<HTMLButtonElement>(null)
  const { blocks } = form.formState.errors
  return (
    <section aria-labelledby="blocks-heading" className="flex flex-col gap-md">
      <h2 id="blocks-heading" className="type-headline-sm">
        {text.blocks}
      </h2>
      {fields.map((field, position) => (
        <BlockFields
          key={field.id}
          form={form}
          position={position}
          last={fields.length - 1}
          onMove={(to) => move(position, to)}
          onRemove={() => {
            remove(position)
            // The pressed button is gone with its Block: the focus goes to where the next one is made.
            addButton.current?.focus()
          }}
        />
      ))}
      <Button
        ref={addButton}
        variant="secondary"
        disabled={fields.length >= MAX_BLOCKS}
        focusableWhenDisabled
        onClick={() => append(newBlock())}
      >
        {text.addBlock}
      </Button>
      <FormError message={blocks?.root?.message ?? blocks?.message} />
      <SeatTotal form={form} />
    </section>
  )
}
