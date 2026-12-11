import { client } from '@/client/client.gen'
import { apiErrorFrom } from '@/lib/errors'
import { countExpectedError, faroStarted } from '@/lib/faro'
import { queryClient } from '@/lib/query-client'
import { readPass } from '@/lib/queue-pass'

// Hey API throws the parsed body of an error answer, or a `TypeError` when the request never got an answer. The error
// interceptor sees both with the response, so it turns the first into an `ApiError` and leaves the second alone.
client.interceptors.error.use((error, response) => {
  // A thrown body is never an `Error`; one that is (a failed second try after a 401) has no answer of its own to show.
  const failure =
    response && !response.ok && !(error instanceof Error) ? apiErrorFrom(response, error) : error
  countExpectedError(failure)
  return failure
})

// The server's clock minus the browser's, in milliseconds, from the `Date` header of the last answer (frontend design
// 3, E2). Countdowns add it to the browser's time so they follow the server's (frontend design 6). Hey API runs
// response interceptors for error answers too, so a failing API still keeps it current.
let clockOffset = 0

export function serverClockOffset(): number {
  return clockOffset
}

function readClock(response: Response): void {
  const server = Date.parse(response.headers.get('Date') ?? '')
  // No header, or one that is not a date (`NaN`): the last value stays.
  if (!Number.isNaN(server)) clockOffset = server - Date.now()
}

client.interceptors.response.use((response) => {
  readClock(response)
  return response
})

// The one place the generated client is configured; nowhere else sets a base URL or headers (react.md, API client).
export function configureApi(): void {
  client.setConfig({
    // Empty on purpose: every call is `/api/v1/...` on the page's own origin (D18). The Vite dev server proxies `/api`,
    // and the same relative paths work behind CloudFront and Nginx. It also overrides a `servers` entry, should the
    // OpenAPI document ever get one.
    baseUrl: '',
    // The generated query options already pass it; this makes a direct SDK call throw too (the 401 retry of 04-06).
    throwOnError: true,
    // Faro patches `window.fetch` when it starts, so a call waits for that and then reads `fetch` afresh: it carries
    // its `traceparent` (low-level 7, Traces). Without Faro there is nothing to wait for.
    fetch: async (request) => {
      await faroStarted()
      return fetch(request)
    },
  })
}

// Clerk, as far as this file uses it (frontend design 3, E3). `components/api-auth.tsx` hands over the real one; a test
// hands over a fake. Narrow on purpose: Clerk's own types are not what this file depends on.
export type ClerkConnection = {
  getToken: (options?: { skipCache?: boolean }) => Promise<string | null>
  // Ends the session and takes the page to `redirectUrl`.
  signOut: (redirectUrl: string) => Promise<void>
  addListener: (callback: (emission: { session?: unknown }) => void) => () => void
}

let clerk: ClerkConnection | null = null

// Clerk keeps the token in memory for a minute and shares it between tabs; the app never stores it (frontend design 3,
// E2). Hey API asks for it on every request of an operation that declares the bearer scheme, which is every `/api/v1`
// operation. A `null` token sends no header at all.
client.setConfig({ auth: async () => (await clerk?.getToken()) ?? undefined })

// Nothing of the account stays on the device (frontend design 3): the cache, and in `sessionStorage` the Seat selection
// and the queue passes, which are all this app keeps there.
function forgetAccount() {
  queryClient.clear()
  sessionStorage.clear()
}

// Returns the function that undoes it. Called once the real Clerk exists (`components/api-auth.tsx`).
export function connectClerk(connection: ClerkConnection): () => void {
  clerk = connection
  // Clerk shares a sign-out with every tab, but only the tab that pressed the button runs our code. The listener runs the
  // same clean-up in the others: when the session goes from signed in to none, and not for a page never signed in.
  let wasSignedIn = false
  const stopListening = connection.addListener(({ session }) => {
    const signedIn = Boolean(session)
    if (wasSignedIn && !signedIn) forgetAccount()
    wasSignedIn = signedIn
  })
  return () => {
    stopListening()
    if (clerk === connection) clerk = null
  }
}

// A stream signs in with Clerk's `__session` cookie (3.22); asking for the token makes Clerk renew it.
export async function refreshSessionCookie(): Promise<void> {
  await clerk?.getToken()
}

// A request's body can be read only once, and `fetch` reads it. So each request is copied before it is sent, and a
// second try is made from the copy (a PUT with a JSON body is sent again whole).
const copies = new WeakMap<Request, Request>()

// A reserve on a queued Show carries the pass (frontend design 3).
function addQueuePass(request: Request): void {
  if (request.method !== 'PUT') return
  const showId = /\/shows\/([^/]+)\/reservation$/.exec(new URL(request.url).pathname)?.[1]
  if (!showId) return
  const pass = readPass(showId, Date.now() + clockOffset)
  if (pass) request.headers.set('Queue-Pass', pass.pass)
}

client.interceptors.request.use((request) => {
  addQueuePass(request)
  copies.set(request, request.clone())
  return request
})

function copyOf(request: Request): Request {
  const copy = copies.get(request)
  if (!copy)
    throw new Error(
      'a request reached the response interceptor without passing the request interceptor',
    )
  return copy
}

// Requests that fail with a 401 at the same moment share one fresh token (frontend design 3, E3); the promise is cleared
// when it settles, so the next 401 asks again.
let freshToken: Promise<string | null> | null = null

function shareFreshToken(connection: ClerkConnection): Promise<string | null> {
  freshToken ??= connection.getToken({ skipCache: true }).finally(() => {
    freshToken = null
  })
  return freshToken
}

// Ends the session once however many requests ask: Clerk signs out and takes the page to sign-in with the page that was
// wanted, then the cache is emptied so the next person on this device sees nothing of this one.
let ending: Promise<void> | null = null

function endSession(connection: ClerkConnection): Promise<void> {
  ending ??= (async () => {
    const wanted = `${location.pathname}${location.search}${location.hash}`
    try {
      await connection.signOut(`/sign-in?redirect_url=${encodeURIComponent(wanted)}`)
    } finally {
      forgetAccount()
    }
  })().finally(() => {
    ending = null
  })
  return ending
}

client.interceptors.response.use(async (response, request) => {
  const connection = clerk
  if (response.status !== 401 || !connection) return response
  // A request that went out with no token is not tried again: a fresh token cannot help a page that is signed out.
  if (!request.headers.has('Authorization')) {
    await endSession(connection)
    return response
  }
  const token = await shareFreshToken(connection)
  if (!token) {
    await endSession(connection)
    return response
  }
  const second = copyOf(request)
  second.headers.set('Authorization', `Bearer ${token}`)
  // Not through the client again, so a second 401 cannot start a third try.
  const retried = await fetch(second)
  readClock(retried)
  if (retried.status === 401) await endSession(connection)
  return retried
})
