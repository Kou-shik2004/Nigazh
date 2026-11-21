import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'

import { App } from '@/app'
import { readEnv } from '@/env'

// The first thing the app does (frontend design 1, Map 1): a missing or wrong setting stops it here, before
// anything is drawn.
export function start(container: HTMLElement | null) {
  readEnv()
  if (!container) {
    throw new Error('index.html has no #root element')
  }
  createRoot(container).render(
    <StrictMode>
      <App />
    </StrictMode>,
  )
}
