import { setupWorker } from 'msw/browser'

// The one MSW worker of the browser project; a test adds its handlers with `worker.use(...)`.
export const worker = setupWorker()
