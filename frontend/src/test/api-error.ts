import { ApiError } from '@/lib/errors'

// An `ApiError` as the client builds it from an error answer, with only what a test cares about.
export function apiError(
  init: { status: number; code: string } & Partial<{
    message: string
    requestId: string | null
    retryAfter: number | null
  }>,
) {
  return new ApiError({
    message: 'the text the API sent',
    errors: [],
    override: false,
    action: null,
    requestId: null,
    retryAfter: null,
    ...init,
  })
}
