import { FormError } from '@/components/form-error'
import { ApiError, errorText } from '@/lib/errors'
import { strings } from '@/strings'

import { handledCodes } from './reserve'

function message(error: ApiError): string {
  if (error.code === 'BOOKING_PAUSED') return strings.seatMap.bookingPaused
  if (error.code === 'UNPAID_LIMIT_REACHED' && error.retryAfter !== null) {
    return strings.seatMap.unpaidLimit(Math.ceil(error.retryAfter / 60))
  }
  return errorText(error)
}

// Codes with their own notice above the map.
const saidElsewhere = ['SEAT_TAKEN', 'CAPTCHA_REQUIRED']

// Why a reserve was refused, where it was asked for. An error of another kind has had its toast.
export function ReserveRefusal({ error }: { error: unknown }) {
  const shown =
    error instanceof ApiError &&
    !saidElsewhere.includes(error.code) &&
    handledCodes.some((code) => code === error.code)
  if (!shown) return null
  return <FormError message={message(error)} />
}
