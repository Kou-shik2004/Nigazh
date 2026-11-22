import { ClerkFailed, ClerkLoading, useAuth } from '@clerk/react'
import { RouterProvider } from '@tanstack/react-router'
import { useEffect, useRef } from 'react'

import { StandaloneShell } from '@/components/app-shell'
import { FullPageState } from '@/components/full-page-state'
import { Spinner } from '@/components/ui/spinner'
import { DEFAULT_RETRY_AFTER_SECONDS } from '@/lib/failure'
import { reloadPage } from '@/lib/reload'
import type { createAppRouter } from '@/router'
import { strings } from '@/strings'

// Waits for Clerk, then gives the router who is signed in (frontend design 2: the router is made once, and its `context`
// changes). Until Clerk has answered nothing is routed, so a signed-in person never sees the signed-out page for a moment
// and a signed-out one never triggers a request.
export function AppRouter({ router }: { router: ReturnType<typeof createAppRouter> }) {
  const { isLoaded, isSignedIn } = useAuth()

  // A change of who is signed in (a sign-out in another tab) does not run the guards again by itself.
  const wasSignedIn = useRef(isSignedIn)
  useEffect(() => {
    if (wasSignedIn.current !== isSignedIn) {
      wasSignedIn.current = isSignedIn
      void router.invalidate()
    }
  }, [isSignedIn, router])

  if (!isLoaded) {
    // Clerk is either still loading, or its script failed to load (blocked, or Clerk is down): then nothing could ever
    // be routed, so the page says so and tries again (3.13, DC9).
    return (
      <>
        <ClerkLoading>
          <output
            aria-label={strings.loading}
            className="flex min-h-dvh items-center justify-center"
          >
            <Spinner className="size-8" />
          </output>
        </ClerkLoading>
        <ClerkFailed>
          <StandaloneShell>
            <FullPageState
              failure={{ kind: 'signInUnavailable', retryAfter: DEFAULT_RETRY_AFTER_SECONDS }}
              onReload={reloadPage}
            />
          </StandaloneShell>
        </ClerkFailed>
      </>
    )
  }
  return <RouterProvider router={router} context={{ auth: { isSignedIn: Boolean(isSignedIn) } }} />
}
