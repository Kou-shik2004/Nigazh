import { useAuth, useClerk } from '@clerk/react'
import { RouterProvider } from '@tanstack/react-router'
import { useEffect, useRef, useState, useSyncExternalStore } from 'react'

import { StandaloneShell } from '@/components/app-shell'
import { FullPageState } from '@/components/full-page-state'
import { DEFAULT_RETRY_AFTER_SECONDS } from '@/lib/failure'
import { reloadPage } from '@/lib/reload'
import type { createAppRouter } from '@/router'

// Clerk's own state of its script: `loading`, `ready`, `degraded` or `error` (its `status` and `status` event).
function useClerkStatus() {
  const clerk = useClerk()
  return useSyncExternalStore(
    (notify) => {
      clerk.on('status', notify)
      return () => clerk.off('status', notify)
    },
    () => clerk.status,
  )
}

// Clerk's first answer, for guards that run before it has loaded.
function waitForClerk() {
  let answer: (signedIn: boolean) => void = () => {}
  const signedIn = new Promise<boolean>((resolve) => {
    answer = resolve
  })
  return { signedIn, answer }
}

// Gives the router who is signed in (frontend design 2: the router is made once, and its `context` changes). The router
// renders at once, so a public page (sign-in, sign-up) does not wait for Clerk's scripts and calls (V1.1 15). A guarded
// page waits for Clerk's answer in its guard (`signedIn`), so a signed-out person never triggers a request and a
// signed-in one never sees a guarded page's sign-in for a moment; until Clerk answers, `isSignedIn` is unknown and the
// header shows no account links.
export function AppRouter({ router }: { router: ReturnType<typeof createAppRouter> }) {
  const { isLoaded, isSignedIn } = useAuth()
  const status = useClerkStatus()
  const [first] = useState(waitForClerk)
  useEffect(() => {
    if (isLoaded) first.answer(Boolean(isSignedIn))
  }, [isLoaded, isSignedIn, first])

  // Who is signed in as the router sees it: unknown until Clerk has loaded.
  const known = isLoaded ? Boolean(isSignedIn) : undefined
  // A change of it (Clerk's first answer, a sign-out in another tab) does not run the guards again by itself, nor give
  // the pages already shown the new context.
  const wasKnown = useRef(known)
  useEffect(() => {
    if (wasKnown.current !== known) {
      wasKnown.current = known
      void router.invalidate()
    }
  }, [known, router])

  // Clerk's script failed to load (blocked, or Clerk is down): no one can sign in, so the page says so and tries again
  // (3.13, DC9).
  if (status === 'error') {
    return (
      <StandaloneShell>
        <FullPageState
          failure={{ kind: 'signInUnavailable', retryAfter: DEFAULT_RETRY_AFTER_SECONDS }}
          onReload={reloadPage}
        />
      </StandaloneShell>
    )
  }
  const auth = {
    isSignedIn: known,
    signedIn: known === undefined ? first.signedIn : Promise.resolve(known),
  }
  return <RouterProvider router={router} context={{ auth }} />
}
