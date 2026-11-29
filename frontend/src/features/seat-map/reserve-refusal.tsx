import { FormError } from '@/components/form-error'
import { ApiError, errorText } from '@/lib/errors'
import { strings } from '@/strings'

import { handledCodes } from './reserve'

// Why a reserve was refused, where it was asked for. A taken Seat has its own notice above the map; an error of
// another kind has had its toast.
export function ReserveRefusal({ error }: { error: unknown }) {
  const shown =
    error instanceof ApiError &&
    error.code !== 'SEAT_TAKEN' &&
    handledCodes.some((code) => code === error.code)
  if (!shown) return null
  return (
    <FormError
      message={error.code === 'BOOKING_PAUSED' ? strings.seatMap.bookingPaused : errorText(error)}
    />
  )
}
