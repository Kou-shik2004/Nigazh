import { describe, expect, it } from 'vitest'

import { ApiError, errorText } from '@/lib/errors'

function apiError(code: string, message = 'the text the API sent') {
  return new ApiError({
    status: 400,
    code,
    message,
    errors: [],
    override: false,
    action: null,
    requestId: null,
    retryAfter: null,
  })
}

// Every code of "One situation, one answer" in low-level 5, written out here, not read from the code under test.
const designCodes = [
  'VALIDATION_FAILED',
  'HOST_NOT_ALLOWED',
  'CAPTCHA_FAILED',
  'CAPTCHA_REQUIRED',
  'UNAUTHORIZED',
  'ACCOUNT_SUSPENDED',
  'FORBIDDEN',
  'NOT_FOUND',
  'METHOD_NOT_ALLOWED',
  'PRECONDITION_REQUIRED',
  'SHOW_CHANGED',
  'PAYLOAD_TOO_LARGE',
  'RATE_LIMITED',
  'SERVICE_BUSY',
  'SERVICE_UNAVAILABLE',
  'BOOKING_PAUSED',
  'PAYMENTS_UNAVAILABLE',
  'POSTERS_UNAVAILABLE',
  'SIGN_IN_UNAVAILABLE',
  'INTERNAL_SERVER_ERROR',
]

describe('errorText', () => {
  it('has a text of our own for every code of the design, and no two are the same', () => {
    const texts = designCodes.map((code) => errorText(apiError(code)))

    for (const text of texts) {
      expect(text).not.toBe('the text the API sent')
      expect(text.length).toBeGreaterThan(10)
    }
    expect(new Set(texts).size).toBe(designCodes.length)
  })

  it.each([
    ['SERVICE_BUSY', 'We are very busy right now. Please try again in a moment.'],
    ['RATE_LIMITED', 'Too many tries. Wait a moment and try again.'],
    ['ACCOUNT_SUSPENDED', 'Your account is suspended.'],
    ['SHOW_CHANGED', 'Someone else changed this Show. Reload the page to see the latest version.'],
  ])('says the exact text of %s', (code, text) => {
    expect(errorText(apiError(code))).toBe(text)
  })

  // A code of one route (a conflict, a missing thing) has no entry yet: the API's message is written for people
  // (standard 03), so it is the better text than a guess.
  it('shows the API message for a code that has no entry', () => {
    expect(errorText(apiError('VENUE_NOT_FOUND', 'This Venue does not exist'))).toBe(
      'This Venue does not exist',
    )
  })

  it('does not take a code from the object prototype', () => {
    expect(errorText(apiError('constructor', 'plain message'))).toBe('plain message')
    expect(errorText(apiError('toString', 'plain message'))).toBe('plain message')
  })

  it('says the connection is the problem for a network failure', () => {
    expect(errorText(new TypeError('Failed to fetch'))).toBe(
      'We could not reach the server. Check your connection and try again.',
    )
  })

  // The three wordings a browser gives a request that got no answer (Chrome, Firefox, Safari 16).
  it.each([
    'Failed to fetch',
    'NetworkError when attempting to fetch resource.',
    'The Internet connection appears to be offline.',
  ])('says the connection is the problem for the browser message %j', (message) => {
    expect(errorText(new TypeError(message))).toBe(
      'We could not reach the server. Check your connection and try again.',
    )
  })

  // A `TypeError` is also what a bug of ours throws (`undefined is not a function`); "check your connection" would send
  // the person the wrong way, so only a network wording counts.
  it('calls a TypeError that is not a network failure a bug of ours', () => {
    expect(errorText(new TypeError('x is not a function'))).toBe(
      'Something went wrong. Please try again.',
    )
  })

  // Not every plain error is the network's: a body that could not be read is a bug of ours, and "check your
  // connection" would send the person the wrong way.
  // A route's error arrives from the router as `unknown`: whatever was thrown, a string or a plain object included.
  it.each([
    ['a string', 'boom'],
    ['a plain object', { code: 'SOMETHING' }],
    ['nothing', undefined],
  ])('says the plain text when what was thrown is %s', (_name, thrown) => {
    expect(errorText(thrown)).toBe('Something went wrong. Please try again.')
  })

  it('does not blame the connection for an error that is not a failed request', () => {
    expect(errorText(new SyntaxError('Unexpected end of JSON input'))).toBe(
      'Something went wrong. Please try again.',
    )
  })
})
