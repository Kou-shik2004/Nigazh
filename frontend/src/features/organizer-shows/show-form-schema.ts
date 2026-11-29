import { z } from 'zod'

import type { OrganizerShow, ShowPatch, ShowRequest } from '@/client/types.gen'
import { zBlockRequest, zShowRequest } from '@/client/zod.gen'
import { istToUtc, utcToIst } from '@/lib/format'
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

// The stored Show as the fields hold it.
export type StoredShow = Pick<
  OrganizerShow,
  | 'venueId'
  | 'name'
  | 'performer'
  | 'description'
  | 'startsAt'
  | 'bookingOpensAt'
  | 'bookingClosesAt'
  | 'refundDeadline'
  | 'ticketLimit'
  | 'queueEnabled'
  | 'blocks'
>

export function toShowValues(show: StoredShow): ShowValues {
  return {
    venueId: show.venueId,
    name: show.name,
    performer: show.performer,
    description: show.description ?? '',
    startsAt: utcToIst(show.startsAt),
    bookingOpensAt: utcToIst(show.bookingOpensAt),
    bookingClosesAt: utcToIst(show.bookingClosesAt),
    refundDeadline: utcToIst(show.refundDeadline),
    ticketLimit: show.ticketLimit,
    queueEnabled: show.queueEnabled,
    blocks: show.blocks.map(({ name, rowCount, seatsPerRow, price }) => ({
      name,
      rowCount,
      seatsPerRow,
      price,
    })),
  }
}

// An edit's own rules (low-level 2): the closing time is stored and cannot be cleared, and once booking has opened the
// Show can only move later.
export function editSchema(initial: ShowValues, open: boolean) {
  return showSchema.superRefine((values, context) => {
    const refuse = (path: string, message: string) => {
      context.addIssue({ code: 'custom', path: [path], message })
    }
    if (!values.bookingClosesAt) refuse('bookingClosesAt', text.bookingClosesAt)
    if (open && values.startsAt < initial.startsAt) refuse('startsAt', text.onlyLater)
  })
}

// Only what changed is sent (a merge): a field left as it was is not named, and a cleared description goes as `null`.
// Both sides go through `toShowRequest`, so they are compared as they would be sent.
export function toShowPatch(initial: ShowValues, values: ShowValues): ShowPatch {
  const before: Record<string, unknown> = toShowRequest(initial)
  return Object.fromEntries(
    Object.entries(toShowRequest(values)).filter(
      ([name, value]) => JSON.stringify(value) !== JSON.stringify(before[name]),
    ),
  )
}
