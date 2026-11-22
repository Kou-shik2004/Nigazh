import { useAuth } from '@clerk/react'
import { RouterProvider } from '@tanstack/react-router'
import { useEffect, useRef } from 'react'

import { Spinner } from '@/components/ui/spinner'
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
    return (
      <output aria-label={strings.loading} className="flex min-h-dvh items-center justify-center">
        <Spinner className="size-8" />
      </output>
    )
  }
  return <RouterProvider router={router} context={{ auth: { isSignedIn: Boolean(isSignedIn) } }} />
}
