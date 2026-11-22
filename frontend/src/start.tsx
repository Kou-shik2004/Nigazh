import { ClerkProvider } from '@clerk/react'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'

import { ApiAuth } from '@/components/api-auth'
import { AppRouter } from '@/components/app-router'
import { readEnv } from '@/env'
import { configureApi } from '@/lib/api'
import { queryClient } from '@/lib/query-client'
import { createAppRouter } from '@/router'

// The first thing the app does (frontend design 1, Map 1): a missing or wrong setting stops it here, before
// anything is drawn.
export function start(container: HTMLElement | null) {
  const env = readEnv()
  if (!container) {
    throw new Error('index.html has no #root element')
  }
  configureApi()
  // Once, here: a router made again would lose its caches (frontend design 2).
  const router = createAppRouter({ queryClient })
  createRoot(container).render(
    <StrictMode>
      {/* The sign-in page is where a person lands after any sign-out, the 401 path's own included. Clerk moves between
          its own steps and to the page after sign-in through the router, so none of it reloads the page. */}
      <ClerkProvider
        publishableKey={env.VITE_CLERK_PUBLISHABLE_KEY}
        afterSignOutUrl="/sign-in"
        routerPush={(to) => router.history.push(to)}
        routerReplace={(to) => router.history.replace(to)}
      >
        <ApiAuth />
        <AppRouter router={router} />
      </ClerkProvider>
    </StrictMode>,
  )
}
