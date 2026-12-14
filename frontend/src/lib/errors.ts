import isNetworkError from 'is-network-error'

import type { ErrorBody, FieldError, WakeInfo } from '@/client/types.gen'
import { zErrorBody } from '@/client/zod.gen'
import { strings } from '@/strings'

// What the API answered when it refused or failed (frontend design 3, E3): the whole body of low-level 5 plus the two
// headers a page may need. `implements ErrorBody` is deliberate: the generated client types every failing call with
// `ErrorBody`, and the error that is really thrown is this class, so it must have every field of that type (a field
// added to the API's error shape stops the build here until it is added). A network failure is not this: it stays the
// plain `TypeError` fetch threw.
export class ApiError extends Error implements ErrorBody {
  readonly status: number
  readonly code: string
  readonly errors: FieldError[]
  readonly override: boolean
  readonly action: ErrorBody['action']
  // Sent only with `WAKING_UP`: where the database's wake is and the usual wait (the sleeping database).
  readonly wake: WakeInfo | null
  readonly requestId: string | null
  readonly retryAfter: number | null

  constructor(init: ErrorBody & { requestId: string | null; retryAfter: number | null }) {
    super(init.message)
    this.name = 'ApiError'
    this.status = init.status
    this.code = init.code
    this.errors = init.errors
    this.override = init.override
    this.action = init.action
    this.wake = init.wake ?? null
    this.requestId = init.requestId
    this.retryAfter = init.retryAfter
  }
}

// The API sends `Retry-After` in whole seconds (low-level 2). HTTP also allows a date; this API never sends one, so
// anything but digits is read as "no value" and the page uses its own default.
function secondsFrom(header: string | null): number | null {
  return header !== null && /^\d+$/.test(header) ? Number(header) : null
}

// The code of an answer that is not in the API's shape (a proxy's page, a body of another shape). It is not one of the
// API's own codes, so it has no entry in the text map.
const UNEXPECTED_RESPONSE = 'UNEXPECTED_RESPONSE'

export function apiErrorFrom(response: Response, body: unknown): ApiError {
  const parsed = zErrorBody.safeParse(body)
  const shared = {
    status: response.status,
    requestId: response.headers.get('X-Request-ID'),
    retryAfter: secondsFrom(response.headers.get('Retry-After')),
  }
  if (!parsed.success) {
    return new ApiError({
      ...shared,
      code: UNEXPECTED_RESPONSE,
      message: strings.unexpectedResponse,
      errors: [],
      override: false,
      action: null,
    })
  }
  // `shared` last: the HTTP status and headers of the answer win over the body's own `status` field.
  return new ApiError({ ...parsed.data, ...shared })
}

// A code the app knows by name: the keys of the text map (`strings.ts`), so a typo fails the type check.
export type ErrorCode = keyof typeof strings.errorTexts

function isErrorCode(code: string): code is ErrorCode {
  return Object.hasOwn(strings.errorTexts, code)
}

// The text to show for an error. A code with an entry gets our text; any other API code (one route's conflict) keeps
// the API's own message, which standard 03 writes for people. A request that got no answer is a `TypeError` from
// `fetch` and says the connection is the problem. Not every `TypeError` is that (`x is not a function` is one too), so
// the library that knows each browser's wording decides. Anything else that was thrown (the router hands a route's
// error over as `unknown`) is a bug of ours and says so plainly.
export function errorText(error: unknown): string {
  if (error instanceof ApiError) {
    return isErrorCode(error.code) ? strings.errorTexts[error.code] : error.message
  }
  return isNetworkError(error) ? strings.networkError : strings.unexpectedResponse
}

// What a guard throws for a signed-in person with the wrong role: the same page as a 403 from the API.
export function forbidden(): ApiError {
  return new ApiError({
    status: 403,
    code: 'FORBIDDEN',
    message: strings.errorTexts.FORBIDDEN,
    errors: [],
    override: false,
    action: null,
    requestId: null,
    retryAfter: null,
  })
}
