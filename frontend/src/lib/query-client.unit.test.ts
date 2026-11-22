import { describe, expect, it } from 'vitest'

import { ApiError } from '@/lib/errors'
import { shouldRetryRead } from '@/lib/query-client'

function apiError(status: number) {
  return new ApiError({
    status,
    code: 'SOME_CODE',
    message: 'a message',
    errors: [],
    override: false,
    action: null,
    requestId: null,
    retryAfter: null,
  })
}

// Frontend design 3, E3: a read is tried again twice on a network error or a 5xx, and never on a 4xx.
// `failureCount` is the library's own count (query-core, retryer.ts): 0 when the first try has failed, 1 after the
// second, 2 after the third.
describe('shouldRetryRead', () => {
  it.each([400, 401, 403, 404, 409, 412, 428, 429, 499])('never retries a %i', (status) => {
    expect(shouldRetryRead(0, apiError(status))).toBe(false)
    expect(shouldRetryRead(1, apiError(status))).toBe(false)
  })

  it.each([500, 502, 503, 504, 599])(
    'retries a %i after the first and the second failure',
    (status) => {
      expect(shouldRetryRead(0, apiError(status))).toBe(true)
      expect(shouldRetryRead(1, apiError(status))).toBe(true)
    },
  )

  it('retries a network failure after the first and the second failure', () => {
    expect(shouldRetryRead(0, new TypeError('Failed to fetch'))).toBe(true)
    expect(shouldRetryRead(1, new TypeError('Failed to fetch'))).toBe(true)
  })

  // Two retries means three tries in all: the third failure is the last.
  it.each([
    ['a 500', apiError(500)],
    ['a 503', apiError(503)],
    ['a network failure', new TypeError('Failed to fetch')],
  ])('stops after the third failure of %s', (_name, error) => {
    expect(shouldRetryRead(2, error)).toBe(false)
    expect(shouldRetryRead(3, error)).toBe(false)
  })
})
