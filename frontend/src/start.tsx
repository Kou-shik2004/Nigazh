import { ClerkProvider } from '@clerk/react'
import { RouterProvider } from '@tanstack/react-router'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'

import { ApiAuth } from '@/components/api-auth'
import { readEnv } from '@/env'
import { configureApi } from '@/lib/api'
import { createAppRouter } from '@/router'

// The first thing the app does (frontend design 1, Map 1): a missing or wrong setting stops it here, before
// anything is drawn.
export function start(container: HTMLElement | null) {
  const env = readEnv()
  if (!container) {
    throw new Error('index.html has no #root element')
  }
  configureApi()
  createRoot(container).render(
    <StrictMode>
      {/* The sign-in page is where a person lands after any sign-out, the 401 path's own included. */}
      <ClerkProvider publishableKey={env.VITE_CLERK_PUBLISHABLE_KEY} afterSignOutUrl="/sign-in">
        <ApiAuth />
        <RouterProvider router={createAppRouter()} />
      </ClerkProvider>
    </StrictMode>,
  )
}
