import { ClerkOfflineError } from '@clerk/react/errors'
import type { Faro } from '@grafana/faro-web-sdk'

import type { Env } from '@/env'
import { ApiError } from '@/lib/errors'
import { isBug } from '@/lib/failure'
import type { createAppRouter } from '@/router'

// Web Vitals, browser errors and browser traces go to Grafana Faro (low-level 7, Browser; frontend design 7). Sentry
// keeps the React crashes. The SDK is in `faro-sdk.ts`, loaded beside the first page.
let faro: Promise<Faro | null> = Promise.resolve(null)

export function startFaro(env: Env, router: ReturnType<typeof createAppRouter>): void {
  const url = env.VITE_FARO_URL
  // Not set: no Faro. Production's address comes with ticket D.
  if (!url) return
  // Read now: the person may be on another page when the SDK arrives.
  const landing = location.href
  faro = import('@/lib/faro-sdk')
    .then(
      ({ initialize }) => initialize(env, url, router, landing),
      // A blocker or a dropped connection, which are no bugs of ours (E8): the app goes on without Faro.
      () => null,
    )
    .catch((error: unknown) => {
      // The set-up failed, which is a bug: monitoring never stops the app, and the error is still reported.
      reportError(error)
      return null
    })
}

// The longest monitoring may hold an API call back. A stalled download of the SDK must not stall the page, which
// should be drawn within 2.5 s (frontend design 9, LCP).
const LONGEST_WAIT_MS = 2000

// The API client waits for this before a call, so the first one carries its trace too (`lib/api.ts`).
export async function faroStarted(): Promise<void> {
  await Promise.race([faro, new Promise((resolve) => setTimeout(resolve, LONGEST_WAIT_MS))])
}

// Faro's download has ended, well or badly.
export async function faroSettled(): Promise<void> {
  await faro
}

// An expected answer or a dropped connection is kept out of Sentry and counted here (frontend design 7, E8). Called for
// every API call that failed.
export function countExpectedError(error: unknown): void {
  if (isBug(error)) return
  let attributes = { status: '0', code: 'OFFLINE' }
  if (error instanceof ApiError) attributes = { status: String(error.status), code: error.code }
  else if (ClerkOfflineError.is(error)) attributes.code = 'SIGN_IN_UNREACHABLE'
  // `skipDedupe`: Faro drops an item equal to the one before it, and the second refusal is a second one.
  void faro.then((started) =>
    started?.api.pushEvent('api_error_expected', attributes, undefined, { skipDedupe: true }),
  )
}
