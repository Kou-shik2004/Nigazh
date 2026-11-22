import * as Sentry from '@sentry/react'
import type { RootOptions } from 'react-dom/client'

import type { Env } from '@/env'
import { isBug } from '@/lib/failure'

// Crash reports (frontend design 7, E8): production builds only, and only bugs. Everything the API meant to say and every
// dropped connection is left out, so the free plan's 5,000 errors a month hold (D22). Returns the options for React's
// `createRoot`: its three error hooks hand Sentry what the root and every boundary catch, the router's included, so a
// crash is reported once. Outside production it starts nothing and returns no hooks, so React keeps logging to the
// console, which is what a developer needs (a hook replaces that logging).
export function startSentry(
  env: Env,
  // A test hands over a transport that keeps the events in the page.
  transport?: NonNullable<Parameters<typeof Sentry.init>[0]>['transport'],
): RootOptions {
  const { VITE_SENTRY_DSN: dsn, VITE_RELEASE: release } = env
  // The schema requires both in production (`env.ts`); a missing one here only means this is not production.
  if (env.VITE_ENVIRONMENT !== 'production' || !dsn || !release) return {}
  Sentry.init({
    dsn,
    release,
    environment: env.VITE_ENVIRONMENT,
    transport,
    // No `tracesSampleRate`: the browser's Sentry does no tracing; Grafana Faro does that (E8).
    beforeSend: (event, hint) => (isBug(hint.originalException) ? event : null),
  })
  return {
    onUncaughtError: Sentry.reactErrorHandler(),
    onCaughtError: Sentry.reactErrorHandler(),
    onRecoverableError: Sentry.reactErrorHandler(),
  }
}
