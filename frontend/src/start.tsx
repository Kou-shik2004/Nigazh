import { RouterProvider } from '@tanstack/react-router'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'

import { readEnv } from '@/env'
import { configureApi } from '@/lib/api'
import { createAppRouter } from '@/router'

// The first thing the app does (frontend design 1, Map 1): a missing or wrong setting stops it here, before
// anything is drawn.
export function start(container: HTMLElement | null) {
  readEnv()
  if (!container) {
    throw new Error('index.html has no #root element')
  }
  configureApi()
  createRoot(container).render(
    <StrictMode>
      <RouterProvider router={createAppRouter()} />
    </StrictMode>,
  )
}
