// The harness's own proof, not a capacity run: a minute of reads at a low fixed rate (an open
// model: the rate does not slow down when the app does).
import { check } from 'k6'
import http from 'k6/http'

import { BASE, BUYERS, SHOWS, WORDS, oneOf, params, showId, unknownId } from './lib/client.js'
import { TARGETS } from './lib/journey.js'

export const options = {
  scenarios: {
    reads: {
      executor: 'constant-arrival-rate',
      rate: 20,
      timeUnit: '1s',
      duration: '1m',
      // 20 a second answered in under 1 s needs 20; the rest is room for a stall.
      preAllocatedVUs: 100,
    },
  },
  // The pass criteria of README.md.
  thresholds: {
    dropped_iterations: ['count==0'],
    http_req_failed: ['rate<0.001'],
    checks: ['rate>0.999'],
    'http_req_duration{route:browse}': TARGETS.pages,
    'http_req_duration{route:search}': TARGETS.pages,
    'http_req_duration{route:show}': TARGETS.pages,
    'http_req_duration{route:seat-map}': TARGETS.pages,
  },
}

function get(buyer, route, path, status = 200) {
  const response = http.get(
    `${BASE}/api/v1${path}`,
    params(buyer, route, { responseCallback: http.expectedStatuses(status) }),
  )
  check(response, { [`${route} answers ${status}`]: (r) => r.status === status })
}

export default function () {
  const buyer = oneOf(BUYERS)
  const pick = Math.random()
  if (pick < 0.3) get(buyer, 'browse', `/shows?page=${oneOf(5)}`)
  else if (pick < 0.45) get(buyer, 'search', `/shows?text=${WORDS[oneOf(WORDS.length) - 1]}`)
  else if (pick < 0.7) get(buyer, 'show', `/shows/${showId(oneOf(SHOWS))}`)
  else if (pick < 0.95) get(buyer, 'seat-map', `/shows/${showId(1)}/seat-map`)
  else get(buyer, 'unknown', `/shows/${unknownId()}`, 404)
}
