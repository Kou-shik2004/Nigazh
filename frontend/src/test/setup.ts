import { cleanup } from '@testing-library/react'
import { afterAll, afterEach, beforeAll } from 'vitest'

import { worker } from '@/test/worker'

// The real stylesheet, so a test reads the styles a person would see (computed values, media queries).
import '@/styles/app.css'

// Setup of the browser project (frontend design 10, E16). A request no test handler answers is an error, so a
// component can never reach a real server by accident (MSW 3 names the option `onUnhandledFrame`).
beforeAll(() => worker.start({ onUnhandledFrame: 'error', quiet: true }))
// Testing Library registers its own cleanup only when the test globals exist; here they do not.
afterEach(() => {
  cleanup()
  worker.resetHandlers()
})
afterAll(() => worker.stop())
