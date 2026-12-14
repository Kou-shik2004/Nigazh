import { ClerkOfflineError } from '@clerk/react/errors'
import isNetworkError from 'is-network-error'

import type { WakeInfo } from '@/client/types.gen'
import { ApiError, type ErrorCode, errorText } from '@/lib/errors'

// What the person should see for an error (frontend design 7, E8; design 2, the full-page states). The route error page,
// the full-page states and the global mutation handler all ask here, so the mapping is written once.
export type Failure =
  | { kind: 'signIn' | 'forbidden' | 'notFound' }
  | { kind: 'suspended' | 'beingDeleted' }
  | { kind: 'backSoon' | 'signInUnavailable'; retryAfter: number }
  // The database sleeps on purpose and this visit woke it (3.13, the sleeping database): the waking page, not "back soon".
  | { kind: 'waking'; retryAfter: number; wake: WakeInfo | null }
  | { kind: 'other'; offline: boolean; message: string; requestId: string | null }

// The API sends `Retry-After: 30` on its 503s (`UNAVAILABLE_RETRY_AFTER_SECONDS`, 3.13: the browser checks again every
// 30 s). It is the wait when an answer has none, and for Clerk, which says nothing about when to come back.
export const DEFAULT_RETRY_AFTER_SECONDS = 30

export function failureOf(error: unknown): Failure {
  // Clerk could not be reached to renew the token: `getToken()` throws this after its own retries (Clerk Core 3). It
  // cannot be told from a device that is offline, and 3.13 gives Clerk being down this one screen.
  if (ClerkOfflineError.is(error)) {
    return { kind: 'signInUnavailable', retryAfter: DEFAULT_RETRY_AFTER_SECONDS }
  }
  if (error instanceof ApiError) {
    const retryAfter = error.retryAfter ?? DEFAULT_RETRY_AFTER_SECONDS
    if (error.status === 401) return { kind: 'signIn' }
    // A 403 never signs anyone out (E3): the account is suspended or being deleted (Clerk signs it out when the erase
    // ends, V1.1 03), or this page is not theirs.
    if (error.status === 403) {
      if (error.code === 'ACCOUNT_SUSPENDED') return { kind: 'suspended' }
      if (error.code === 'ACCOUNT_BEING_DELETED') return { kind: 'beingDeleted' }
      return { kind: 'forbidden' }
    }
    if (error.status === 404) return { kind: 'notFound' }
    // The app sends it as 503; Nginx, answering for the app while its copies restart in a deploy, as 502 or 504
    // (low-level 3). The code alone decides.
    if (error.code === 'SERVICE_UNAVAILABLE') {
      return { kind: 'backSoon', retryAfter }
    }
    if (error.code === 'WAKING_UP') return { kind: 'waking', retryAfter, wake: error.wake }
    if (error.status === 503 && error.code === 'SIGN_IN_UNAVAILABLE') {
      return { kind: 'signInUnavailable', retryAfter }
    }
    return { kind: 'other', offline: false, message: errorText(error), requestId: error.requestId }
  }
  return {
    kind: 'other',
    offline: isNetworkError(error),
    message: errorText(error),
    requestId: null,
  }
}

export type FullPageFailure = Extract<
  Failure,
  { kind: 'suspended' | 'beingDeleted' | 'backSoon' | 'waking' | 'signInUnavailable' }
>

// The failures that replace the whole page wherever they happen, a mutation's included (a page shows every other error
// in place). Returns null for those.
export function fullPageFailureOf(error: unknown): FullPageFailure | null {
  const failure = failureOf(error)
  return failure.kind === 'suspended' ||
    failure.kind === 'beingDeleted' ||
    failure.kind === 'backSoon' ||
    failure.kind === 'waking' ||
    failure.kind === 'signInUnavailable'
    ? failure
    : null
}

// The 503s a page expects and shows in plain words (frontend design 7, E8). `SERVICE_BUSY` is not in E8's list, but it is
// the same kind: the API logs it as a warning (D22), and a busy spell would use up Sentry's 5,000 errors a month.
const EXPECTED_UNAVAILABLE: ErrorCode[] = [
  'SERVICE_UNAVAILABLE',
  'WAKING_UP',
  'BOOKING_PAUSED',
  'PAYMENTS_UNAVAILABLE',
  'POSTERS_UNAVAILABLE',
  'SIGN_IN_UNAVAILABLE',
  'SERVICE_BUSY',
]

// Whether an error is a bug of ours, the only kind Sentry gets (E8, D22). An answer the API meant to send (any status
// under 500, the expected 503 codes) and a connection that dropped are not.
export function isBug(error: unknown): boolean {
  if (ClerkOfflineError.is(error) || isNetworkError(error)) return false
  if (error instanceof ApiError) {
    return error.status >= 500 && !EXPECTED_UNAVAILABLE.some((code) => code === error.code)
  }
  return true
}
