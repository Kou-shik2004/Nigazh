import { z } from 'zod'

import type { ShowRequest } from '@/client/types.gen'
import { zBlockRequest, zShowRequest } from '@/client/zod.gen'
import { istToUtc } from '@/lib/format'
import { seatCount } from '@/lib/seat-layout'
import { strings } from '@/strings'

// The server's own caps (low-level 1 and 2); the OpenAPI document does not carry the Seat total.
export const SEAT_CAP = 15_000
export const MAX_BLOCKS = 20
const MAX_PRICE = 500_000

const text = strings.showForm.invalid

// The fields hold what their inputs hold: India time as `datetime-local` text, numbers read by React Hook Form
// (`valueAsNumber`), a price as the typed decimal text so no binary fraction changes it. The text limits are the
// generated schema's (frontend design 4, Forms); the rules over several fields are a UX copy of the server's.
const blockSchema = zBlockRequest.extend({
  price: z.string().refine((price) => {
    return /^\d+(\.\d{1,2})?$/.test(price) && Number(price) > 0 && Number(price) <= MAX_PRICE
  }),
})

const time = z.string().min(1)

export const showSchema = z
  .object({
    venueId: zShowRequest.shape.venueId,
    name: zShowRequest.shape.name,
    performer: zShowRequest.shape.performer,
    description: zShowRequest.shape.description.unwrap().unwrap(),
    startsAt: time,
    bookingOpensAt: time,
    bookingClosesAt: z.string(),
    refundDeadline: time,
    ticketLimit: zShowRequest.shape.ticketLimit.unwrap().unwrap(),
    queueEnabled: z.boolean(),
    blocks: z.array(blockSchema).min(1).max(MAX_BLOCKS),
  })
  .superRefine((values, context) => {
    const refuse = (path: string, message: string) => {
      context.addIssue({ code: 'custom', path: [path], message })
    }
    // `datetime-local` texts of one shape sort as the times they name.
    const closes = values.bookingClosesAt || values.startsAt
    if (values.bookingOpensAt > closes) refuse('bookingOpensAt', text.opensAfterCloses)
    if (values.bookingClosesAt > values.startsAt) refuse('bookingClosesAt', text.afterStart)
    if (values.refundDeadline > values.startsAt) refuse('refundDeadline', text.afterStart)
    if (seatCount(values.blocks) > SEAT_CAP) refuse('blocks', text.tooManySeats)
  })

export type ShowValues = z.input<typeof showSchema>

export const newBlock = () => ({ name: '', rowCount: 10, seatsPerRow: 20, price: '' })

export const newShowValues = (): ShowValues => ({
  venueId: '',
  name: '',
  performer: '',
  description: '',
  startsAt: '',
  bookingOpensAt: '',
  bookingClosesAt: '',
  refundDeadline: '',
  ticketLimit: 4,
  queueEnabled: false,
  blocks: [newBlock()],
})

// Empty optional fields go as `null` (standard 11, F34); a time left empty means "the start" for booking close.
export function toShowRequest(values: ShowValues): ShowRequest {
  return {
    ...values,
    description: values.description?.trim() ? values.description : null,
    startsAt: istToUtc(values.startsAt),
    bookingOpensAt: istToUtc(values.bookingOpensAt),
    bookingClosesAt: values.bookingClosesAt ? istToUtc(values.bookingClosesAt) : null,
    refundDeadline: istToUtc(values.refundDeadline),
  }
}
