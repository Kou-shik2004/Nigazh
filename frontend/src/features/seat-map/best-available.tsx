import { zodResolver } from '@hookform/resolvers/zod'
import { useId } from 'react'
import { useForm } from 'react-hook-form'
import { z } from 'zod'

import type { ReserveRequest, ShowDetail } from '@/client/types.gen'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'
import { SelectField, TextField } from '@/components/ui/text-field'
import { strings } from '@/strings'

import { type useReserve, useToCheckout, useToQueue } from './reserve'
import { ReserveRefusal } from './reserve-refusal'

const text = strings.seatMap.best

function schemaFor(limit: number) {
  const countInvalid = text.countInvalid(limit)
  return z.object({
    blockId: z.string(),
    count: z.int({ error: countInvalid }).min(1, countInvalid).max(limit, countInvalid),
  }) satisfies z.ZodType<ReserveRequest>
}

// Seats side by side in a Block, picked by the server, for a Buyer who does not want the map (frontend design 5).
export function BestAvailable({
  show,
  reserve,
  busy,
}: {
  show: ShowDetail
  reserve: ReturnType<typeof useReserve>
  // A reserve is on its way, from this form or from "Continue".
  busy: boolean
}) {
  const headingId = useId()
  const toCheckout = useToCheckout(show.id)
  const toQueue = useToQueue(show.id)
  const form = useForm<z.output<ReturnType<typeof schemaFor>>>({
    resolver: zodResolver(schemaFor(show.ticketLimit)),
    mode: 'onBlur',
    defaultValues: { blockId: show.blocks[0]?.id ?? '', count: 1 },
  })
  const submit = form.handleSubmit((body) => {
    if (busy) return
    reserve.mutate({ path: { showId: show.id }, body }, { onSuccess: toCheckout, onError: toQueue })
  })
  return (
    <form
      noValidate
      aria-labelledby={headingId}
      onSubmit={(event) => void submit(event)}
      className="flex flex-col gap-md rounded-lg border border-border bg-surface p-lg"
    >
      <h2 id={headingId} className="type-headline-sm">
        {text.heading}
      </h2>
      <SelectField label={text.block} {...form.register('blockId')}>
        {show.blocks.map((block) => (
          <option key={block.id} value={block.id}>
            {block.name}
          </option>
        ))}
      </SelectField>
      <TextField
        label={text.count}
        type="number"
        min={1}
        max={show.ticketLimit}
        error={form.formState.errors.count?.message}
        {...form.register('count', { valueAsNumber: true })}
      />
      <ReserveRefusal error={reserve.error} />
      <Button
        type="submit"
        variant="secondary"
        disabled={busy}
        focusableWhenDisabled
        aria-busy={reserve.isPending}
      >
        {reserve.isPending && <Spinner />}
        {text.submit}
      </Button>
    </form>
  )
}
