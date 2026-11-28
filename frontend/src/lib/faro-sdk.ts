import {
  ErrorsInstrumentation,
  type Faro,
  initializeFaro,
  SessionInstrumentation,
  type TransportItem,
  WebVitalsInstrumentation,
} from '@grafana/faro-web-sdk'
import { TracingInstrumentation } from '@grafana/faro-web-tracing'

import type { Env } from '@/env'
import type { createAppRouter } from '@/router'

// The Faro SDK and its set-up. Only `lib/faro.ts` imports this file, and with `import()`: it is a chunk of its own, so
// the first page does not wait for it (frontend design 9, Bundle budget).

type Router = ReturnType<typeof createAppRouter>

// Only the instrumentations named here run: the SDK's full set also records what is clicked, the console and every
// file's address, which can hold personal data.
export function initialize(env: Env, url: string, router: Router, landing: string): Faro {
  return initializeFaro({
    url,
    app: { name: 'browser', version: env.VITE_RELEASE, environment: env.VITE_ENVIRONMENT },
    instrumentations: [
      new ErrorsInstrumentation(),
      new WebVitalsInstrumentation(),
      // The session ID stays in `sessionStorage` (frontend design 8, the cookie notice row).
      new SessionInstrumentation(),
      // Puts `traceparent` on the traced requests, so FastAPI continues the browser's trace (low-level 7, Traces).
      new TracingInstrumentation(),
    ],
    // Only calls to our own API are traced: Clerk's addresses hold its session IDs, and no other host may get a
    // `traceparent`.
    ignoreUrls: [new RegExp(`^(?!${asPattern(`${location.origin}/api/`)})`)],
    beforeSend: (item) => withoutPersonalData(item, router, landing),
  })
}

// The text as a pattern that matches only itself (`RegExp.escape` is newer than the browsers we support).
const asPattern = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

const email = /[\w.+-]+@[\w-]+(?:\.[\w-]+)+/g
// The query and the fragment of an address, whole or from its path. Brackets and `'` can stand unencoded in a query, so
// only a space or a double quote ends it.
const query = /((?:https?:\/\/|\/)[^\s?#"]*)[?#][^\s"]*/g
// Every ID in our addresses is a UUID.
const uuid = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/gi
// Clerk's IDs (a user, a session, a client, an organization, a sign-in or sign-up), which its errors can name.
const clerkId = /\b(?:user|sess|client|org|sia|sua)_[A-Za-z0-9]{20,}/g

function scrub(value: unknown): unknown {
  if (typeof value === 'string') {
    return value
      .replace(email, '{email}')
      .replace(query, '$1')
      .replace(uuid, '{id}')
      .replace(clerkId, '{id}')
  }
  if (Array.isArray(value)) return value.map(scrub)
  if (typeof value !== 'object' || value === null) return value
  return Object.fromEntries(Object.entries(value).map(([key, inner]) => [key, scrub(inner)]))
}

// A page is named by its route, never by its address (low-level 7, Personal data).
function pageTemplate(router: Router, href: string): string {
  const matches = router.matchRoutes(new URL(href).pathname)
  const last = matches.at(-1)
  const found = last && !matches.some((match) => match._notFound || match.status === 'notFound')
  // An index route's path ends with a slash (`/shows/`); the page's address does not.
  return `${location.origin}${found ? last.fullPath.replace(/(.)\/$/, '$1') : '/(not-found)'}`
}

function withoutPersonalData(item: TransportItem, router: Router, landing: string): TransportItem {
  // Web Vitals belong to the document that was loaded, and some arrive only when the tab is closed, on another page.
  const vital =
    item.type === 'measurement' && (item.payload as { type?: string }).type === 'web-vitals'
  const href = vital ? landing : item.meta.page?.url
  const clean = scrub(item) as TransportItem
  if (href) clean.meta.page = { ...clean.meta.page, url: pageTemplate(router, href) }
  return clean
}
