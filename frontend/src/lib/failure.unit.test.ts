import { ClerkOfflineError } from '@clerk/react/errors'
import { describe, expect, it } from 'vitest'

import { failureOf, fullPageFailureOf, isBug } from '@/lib/failure'
import { apiError } from '@/test/api-error'

describe('failureOf', () => {
  it.each([
    ['a 401', { status: 401, code: 'UNAUTHORIZED' }, { kind: 'signIn' }],
    ['a suspended account', { status: 403, code: 'ACCOUNT_SUSPENDED' }, { kind: 'suspended' }],
    ['a refused 403', { status: 403, code: 'FORBIDDEN' }, { kind: 'forbidden' }],
    [
      'a 403 with a code of one route',
      { status: 403, code: 'NOT_YOUR_SHOW' },
      { kind: 'forbidden' },
    ],
    ['a 404', { status: 404, code: 'NOT_FOUND' }, { kind: 'notFound' }],
    ['a 404 of one kind of thing', { status: 404, code: 'SHOW_NOT_FOUND' }, { kind: 'notFound' }],
  ])('maps %s to its page', (_name, init, failure) => {
    expect(failureOf(apiError(init))).toEqual(failure)
  })

  it('keeps the seconds the API asked to wait before trying again', () => {
    const error = apiError({ status: 503, code: 'SERVICE_UNAVAILABLE', retryAfter: 12 })

    expect(failureOf(error)).toEqual({ kind: 'backSoon', retryAfter: 12 })
  })

  it('waits 30 seconds when the API gave no Retry-After', () => {
    const error = apiError({ status: 503, code: 'SERVICE_UNAVAILABLE', retryAfter: null })

    expect(failureOf(error)).toEqual({ kind: 'backSoon', retryAfter: 30 })
  })

  // Nginx answers for the app while its copies restart in a deploy (low-level 3): the same code, with the gateway's
  // own status and `Retry-After: 30`. Seen live on 4 Dec (18-07).
  it.each([502, 504])('shows "back soon" for Nginx’s %i during a deploy', (status) => {
    const error = apiError({ status, code: 'SERVICE_UNAVAILABLE', retryAfter: 30 })

    expect(failureOf(error)).toEqual({ kind: 'backSoon', retryAfter: 30 })
    expect(fullPageFailureOf(error)?.kind).toBe('backSoon')
  })

  it('waits only as long as the API said, even when that is zero', () => {
    const error = apiError({ status: 503, code: 'SERVICE_UNAVAILABLE', retryAfter: 0 })

    expect(failureOf(error)).toEqual({ kind: 'backSoon', retryAfter: 0 })
  })

  it('says sign-in is unavailable for the code of the API and for Clerk not being reachable', () => {
    const fromApi = apiError({ status: 503, code: 'SIGN_IN_UNAVAILABLE', retryAfter: 7 })
    const fromClerk = new ClerkOfflineError('The device is offline')

    expect(failureOf(fromApi)).toEqual({ kind: 'signInUnavailable', retryAfter: 7 })
    expect(failureOf(fromClerk)).toEqual({ kind: 'signInUnavailable', retryAfter: 30 })
  })

  it('shows the text of a 503 that a page would show in place, with the request ID', () => {
    const error = apiError({ status: 503, code: 'BOOKING_PAUSED', requestId: 'req-1' })

    expect(failureOf(error)).toEqual({
      kind: 'other',
      offline: false,
      message: 'Booking is paused for a moment. You can still browse shows.',
      requestId: 'req-1',
    })
  })

  it('gives a server error our plain text and its request ID', () => {
    const error = apiError({ status: 500, code: 'INTERNAL_SERVER_ERROR', requestId: 'req-2' })

    expect(failureOf(error)).toEqual({
      kind: 'other',
      offline: false,
      message: 'Something went wrong on our side. Please try again.',
      requestId: 'req-2',
    })
  })

  it('tells a request that got no answer from a bug that is also a TypeError', () => {
    const offline = failureOf(new TypeError('Failed to fetch'))
    const bug = failureOf(new TypeError('x is not a function'))

    expect(offline).toEqual({
      kind: 'other',
      offline: true,
      message: 'We could not reach the server. Check your connection and try again.',
      requestId: null,
    })
    expect(bug).toEqual({
      kind: 'other',
      offline: false,
      message: 'Something went wrong. Please try again.',
      requestId: null,
    })
  })

  it('treats anything else that was thrown as a bug of ours', () => {
    expect(failureOf(new Error('boom'))).toEqual({
      kind: 'other',
      offline: false,
      message: 'Something went wrong. Please try again.',
      requestId: null,
    })
    expect(failureOf('a string')).toMatchObject({ kind: 'other', offline: false })
  })
})

describe('fullPageFailureOf', () => {
  it.each([
    ['a suspended account', apiError({ status: 403, code: 'ACCOUNT_SUSPENDED' }), 'suspended'],
    ['the back soon code', apiError({ status: 503, code: 'SERVICE_UNAVAILABLE' }), 'backSoon'],
    [
      'the sign-in code',
      apiError({ status: 503, code: 'SIGN_IN_UNAVAILABLE' }),
      'signInUnavailable',
    ],
    ['Clerk not reachable', new ClerkOfflineError('offline'), 'signInUnavailable'],
  ])('takes over the whole page for %s', (_name, error, kind) => {
    expect(fullPageFailureOf(error)?.kind).toBe(kind)
  })

  it.each([
    ['a refused 403', apiError({ status: 403, code: 'FORBIDDEN' })],
    ['a 404', apiError({ status: 404, code: 'NOT_FOUND' })],
    ['a paused booking', apiError({ status: 503, code: 'BOOKING_PAUSED' })],
    ['a validation error', apiError({ status: 422, code: 'VALIDATION_FAILED' })],
    ['a request that got no answer', new TypeError('Failed to fetch')],
  ])('leaves %s to the page that asked', (_name, error) => {
    expect(fullPageFailureOf(error)).toBeNull()
  })
})

// Only a bug of ours is worth one of Sentry's 5,000 errors a month (E8, D22): an error the API meant to send, or a
// connection that dropped, is counted in Faro instead. The codes are the design's, written out here.
describe('isBug', () => {
  it.each([
    ['a 400', apiError({ status: 400, code: 'VALIDATION_FAILED' })],
    ['a 401', apiError({ status: 401, code: 'UNAUTHORIZED' })],
    ['a 403', apiError({ status: 403, code: 'FORBIDDEN' })],
    ['a 404', apiError({ status: 404, code: 'NOT_FOUND' })],
    ['a 409', apiError({ status: 409, code: 'SEAT_TAKEN' })],
    ['a 429', apiError({ status: 429, code: 'RATE_LIMITED' })],
    ['the last status under 500', apiError({ status: 499, code: 'ANYTHING' })],
    ['the back soon 503', apiError({ status: 503, code: 'SERVICE_UNAVAILABLE' })],
    ['the paused booking 503', apiError({ status: 503, code: 'BOOKING_PAUSED' })],
    ['the payments 503', apiError({ status: 503, code: 'PAYMENTS_UNAVAILABLE' })],
    ['the Posters 503', apiError({ status: 503, code: 'POSTERS_UNAVAILABLE' })],
    ['the sign-in 503', apiError({ status: 503, code: 'SIGN_IN_UNAVAILABLE' })],
    [
      'the busy 503 (the API logs it as a warning, like the others)',
      apiError({ status: 503, code: 'SERVICE_BUSY' }),
    ],
    ['Clerk not reachable', new ClerkOfflineError('offline')],
    ["Chrome's dropped connection", new TypeError('Failed to fetch')],
    [
      "Firefox's dropped connection",
      new TypeError('NetworkError when attempting to fetch resource.'),
    ],
  ])('is not a bug: %s', (_name, error) => {
    expect(isBug(error)).toBe(false)
  })

  it.each([
    ['the first status of 500', apiError({ status: 500, code: 'INTERNAL_SERVER_ERROR' })],
    ['a 502', apiError({ status: 502, code: 'UNEXPECTED_RESPONSE' })],
    ['a 503 with a code that is not expected', apiError({ status: 503, code: 'SOMETHING_NEW' })],
    ['a TypeError that is not the network', new TypeError('x is not a function')],
    ['an Error', new Error('boom')],
    ['a thrown string', 'boom'],
  ])('is a bug: %s', (_name, error) => {
    expect(isBug(error)).toBe(true)
  })
})
