import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'

import {
  bookingsCancelBookingMutation,
  bookingsListBookingsInfiniteQueryKey,
  bookingsRequestRefundMutation,
} from '@/client/@tanstack/react-query.gen'
import type { BookingRead } from '@/client/types.gen'
import { ConfirmDialog } from '@/components/confirm-dialog'
import { type ErrorCode, errorText } from '@/lib/errors'
import { formatRupees } from '@/lib/format'
import { useServerNow } from '@/lib/use-countdown'
import { strings } from '@/strings'

import { bookingOptions } from './queries'

const text = strings.bookings

// Said inside the dialog that asked (frontend design 4).
const handledCodes: ErrorCode[] = [
  'BOOKING_NOT_CANCELLABLE',
  'REFUND_NOT_AVAILABLE',
  'PAYMENT_SETTLING',
]

// The returned Booking replaces the page's, and the lists are read again (frontend design 3, F70).
function useBookingChanged(bookingId: string) {
  const queryClient = useQueryClient()
  return (booking: BookingRead) => {
    queryClient.setQueryData(bookingOptions(bookingId).queryKey, booking)
    return queryClient.invalidateQueries({ queryKey: bookingsListBookingsInfiniteQueryKey() })
  }
}

// What the cancel gives back, from the API's own amount: the browser works nothing out (low-level 2).
function consequence({ cancelRefund, show }: BookingRead): string {
  if (cancelRefund === null || Number(cancelRefund) === 0) return text.cancel.noRefund
  const amount = formatRupees(cancelRefund)
  // A cancelled Show gives everything back, the fee too (3.7).
  return show.status === 'cancelled' ? text.cancel.all(amount) : text.cancel.feeKept(amount)
}

function CancelBooking({ booking }: { booking: BookingRead }) {
  const [open, setOpen] = useState(false)
  const changed = useBookingChanged(booking.id)
  const queryClient = useQueryClient()
  // Read again when the dialog opens: the amount changes at the refund deadline, and a cancel cannot be undone.
  const read = useQuery(bookingOptions(booking.id))
  const cancel = useMutation({
    ...bookingsCancelBookingMutation(),
    meta: { handledCodes },
    onSuccess: (updated) => {
      setOpen(false)
      return changed(updated)
    },
  })
  // Kept while the dialog is open, so a refusal stays on screen.
  if (booking.cancelRefund === null && !open) return null
  return (
    <ConfirmDialog
      trigger={text.cancel.trigger}
      title={text.cancel.title}
      consequence={consequence(booking)}
      confirm={text.cancel.confirm}
      keep={text.cancel.keep}
      open={open}
      pending={cancel.isPending}
      confirmDisabled={read.isFetching || read.isError}
      error={cancel.error ? errorText(cancel.error) : null}
      onOpenChange={(next) => {
        setOpen(next)
        if (next) {
          void read.refetch()
          return
        }
        // After a refusal the Booking is not what the page shows: read it again.
        if (cancel.error) void queryClient.invalidateQueries(bookingOptions(booking.id))
        cancel.reset()
      }}
      onConfirm={() => cancel.mutate({ path: { bookingId: booking.id } })}
    />
  )
}

// Offered after a date or time change, inside its window (3.7).
function RequestRefund({ booking }: { booking: BookingRead }) {
  const [open, setOpen] = useState(false)
  const now = useServerNow()
  const changed = useBookingChanged(booking.id)
  const queryClient = useQueryClient()
  const request = useMutation({
    ...bookingsRequestRefundMutation(),
    meta: { handledCodes },
    onSuccess: (updated) => {
      setOpen(false)
      return changed(updated)
    },
  })
  const allowed =
    booking.status === 'confirmed' &&
    // A cancelled Show refunds by itself; the server refuses a request.
    booking.show.status !== 'cancelled' &&
    booking.refundStatus === 'none' &&
    booking.refundRequestEndsAt !== null &&
    Date.parse(booking.refundRequestEndsAt) > now
  if (!allowed && !open) return null
  return (
    <ConfirmDialog
      trigger={text.refundRequest.trigger}
      title={text.refundRequest.title}
      consequence={text.refundRequest.consequence}
      confirm={text.refundRequest.confirm}
      keep={text.refundRequest.keep}
      open={open}
      pending={request.isPending}
      error={request.error ? errorText(request.error) : null}
      onOpenChange={(next) => {
        setOpen(next)
        if (next) return
        if (request.error) void queryClient.invalidateQueries(bookingOptions(booking.id))
        request.reset()
      }}
      onConfirm={() => request.mutate({ path: { bookingId: booking.id } })}
    />
  )
}

export function BookingActions({ booking }: { booking: BookingRead }) {
  return (
    <div className="flex flex-wrap gap-sm">
      <RequestRefund booking={booking} />
      <CancelBooking booking={booking} />
    </div>
  )
}
