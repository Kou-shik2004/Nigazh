// A live stream (server-sent events) as the browser holds it: signed in by the `__session` cookie with our `Origin`,
// opened again after a random 1 to 5 s when it ends (3.3, 3.10). Needs k6 with xk6-sse (build-k6.sh).
import sse from 'k6/x/sse'
import { sleep } from 'k6'
import { Counter } from 'k6/metrics'

import { token } from './auth.js'
import { BASE, params } from './client.js'

export const opened = new Counter('streams_opened')
export const reopened = new Counter('streams_reopened')
export const streamRefused = new Counter('streams_refused')

const ORIGIN = __ENV.ORIGIN || 'http://localhost:8080'

function headers(buyer, device) {
  return {
    Cookie: [`__session=${token(buyer)}`, device].filter(Boolean).join('; '),
    Origin: ORIGIN,
    'CloudFront-Viewer-Address': params(buyer, 'stream').headers['CloudFront-Viewer-Address'],
  }
}

// Keeps a stream open until `until()` says it is over. `heard(event)` gets each named event and returns true to
// stop; `reconnected()` runs before each reopening. The server's ping every 15 s is what lets an idle stream end.
// Returns the status of a refused open that is final (404), otherwise nothing.
export function follow(buyer, device, route, path, until, heard, reconnected = null) {
  let first = true
  while (!until()) {
    if (!first) {
      sleep(1 + 4 * Math.random())
      if (until()) return
      reopened.add(1, { route })
      if (reconnected) reconnected()
    }
    first = false
    let done = false
    const response = sse.open(
      `${BASE}/api/v1${path}`,
      { headers: headers(buyer, device), tags: { route, name: route } },
      (client) => {
        client.on('event', (event) => {
          if (event.name && heard(event)) done = true
          if (done || until()) client.close()
        })
        // A cut connection: the loop opens it again.
        client.on('error', () => {})
      },
    )
    if (done) return
    if (response && response.status === 200) {
      opened.add(1, { route })
    } else {
      streamRefused.add(1, { route, status: String(response ? response.status : 0) })
      if (response && response.status === 404) return 404
    }
  }
}
