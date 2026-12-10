import { ClerkProvider } from '@clerk/react'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'

import { ApiAuth } from '@/components/api-auth'
import { AppRouter } from '@/components/app-router'
import { readEnv } from '@/env'
import { configureApi } from '@/lib/api'
import { reloadOnStaleChunk } from '@/lib/chunk-reload'
import { clerkAppearance, clerkLocalization } from '@/lib/clerk-appearance'
import { faroSettled, startFaro } from '@/lib/faro'
import { queryClient } from '@/lib/query-client'
import { reloadPage } from '@/lib/reload'
import { startSentry } from '@/lib/sentry'
import { createAppRouter } from '@/router'

// The first thing the app does (frontend design 1, Map 1): a missing or wrong setting stops it here, before
// anything is drawn. Returns the function that undoes it (the page itself never calls it; the tests do, so one test's
// app does not keep running into the next).
export function start(container: HTMLElement | null): () => void {
  const env = readEnv()
  // Map 1: the settings, then crash reports, so a crash in anything below is caught. Only a production build sends any.
  const rootOptions = startSentry(env)
  if (!container) {
    throw new Error('index.html has no #root element')
  }
  configureApi()
  // Once, here: a router made again would lose its caches (frontend design 2).
  const router = createAppRouter({ queryClient })
  // Map 1: Faro, before Clerk and the first API call, so that call carries its trace. It names pages by their route.
  startFaro(env, router)
  // A tab left open across a deploy asks for a file that is gone; one reload loads the new build (frontend design 7, E8).
  // Only after Faro's download has ended: the handler cannot tell whose file is missing, and a blocked SDK must not
  // reload the page. This page's `index.html` was just loaded, so nothing is stale that early.
  let stopped = false
  let stopReloading: (() => void) | undefined
  void faroSettled().then(() => {
    // A stop that came first leaves nothing behind.
    if (!stopped) {
      stopReloading = reloadOnStaleChunk({
        isNavigating: () => router.state.isLoading,
        reload: reloadPage,
      })
    }
  })
  const root = createRoot(container, rootOptions)
  root.render(
    <StrictMode>
      {/* The sign-in page is where a person lands after any sign-out, the 401 path's own included. Clerk moves between
          its own steps and to the page after sign-in through the router, so none of it reloads the page. */}
      <ClerkProvider
        publishableKey={env.VITE_CLERK_PUBLISHABLE_KEY}
        appearance={clerkAppearance}
        localization={clerkLocalization}
        afterSignOutUrl="/sign-in"
        routerPush={(to) => router.history.push(to)}
        routerReplace={(to) => router.history.replace(to)}
      >
        <ApiAuth />
        <AppRouter router={router} />
      </ClerkProvider>
    </StrictMode>,
  )
  // Unmounting also runs `ApiAuth`'s clean-up, which takes Clerk back from the API client.
  return () => {
    stopped = true
    stopReloading?.()
    root.unmount()
  }
}
