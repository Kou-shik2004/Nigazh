import { http, HttpResponse, sse } from 'msw'

// The Show overview reads the sales and opens their stream; a test about something else answers both quietly.
export const salesHandlers = [
  sse('/api/v1/organizer/shows/:showId/sales/stream', () => undefined),
  http.get('/api/v1/organizer/shows/:showId/sales', () => HttpResponse.json({ blocks: [] })),
]
