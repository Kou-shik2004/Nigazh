// What the step and mixed runs share: one Buyer's arrival, the held phase and its pass criteria.
import { check } from 'k6'
import http from 'k6/http'

import { BASE, BUYERS, SHOWS, oneOf, params, showId, unknownId } from './client.js'

export const WARMUP = __ENV.WARMUP || '30s'
export const HOLD = __ENV.HOLD || '3m'

export function request(buyer, method, route, path, statuses, body = null) {
  const extra = { responseCallback: http.expectedStatuses(...statuses), timeout: '30s' }
  const options = params(buyer, route, extra)
  if (body !== null) options.headers['Content-Type'] = 'application/json'
  const response = http.request(method, `${BASE}/api/v1${path}`, body, options)
  check(response, { [`${route} answers as expected`]: (r) => statuses.includes(r.status) })
  return response
}

// A Buyer arriving at the sale: the Show page, then its seat map. 5% also ask for a Show that does
// not exist (standard 14, Data).
export function arrive() {
  const buyer = oneOf(BUYERS)
  if (Math.random() < 0.05) request(buyer, 'GET', 'unknown', `/shows/${unknownId()}`, [404])
  request(buyer, 'GET', 'show', `/shows/${showId(1)}`, [200])
  request(buyer, 'GET', 'seat-map', `/shows/${showId(1)}/seat-map`, [200])
}

export const otherShow = () => showId(1 + oneOf(SHOWS - 1))

// One load as two scenarios: a ramp that is not judged, then the held rate that is. Enough virtual
// users for iterations of 2 s; past 3,000 the answers are over that anyway, and the drops say so.
export function warmedUp(name, rate, exec) {
  const vus = Math.min(2 * rate, 3000) + 50
  return {
    [`${name}-warmup`]: {
      executor: 'ramping-arrival-rate',
      exec,
      startRate: 1,
      timeUnit: '1s',
      stages: [{ target: rate, duration: WARMUP }],
      preAllocatedVUs: vus,
      gracefulStop: '0s',
    },
    [name]: {
      executor: 'constant-arrival-rate',
      exec,
      rate,
      timeUnit: '1s',
      duration: HOLD,
      startTime: WARMUP,
      preAllocatedVUs: vus,
      tags: { phase: 'hold' },
    },
  }
}

// The latency targets of low-level 7 (Targets, 17-12), the same numbers as the alerts: the share of requests under
// the limit is the percentile. k6 times the request through Nginx, so its numbers are a few ms above the app's own.
export const TARGETS = {
  pages: ['p(99.9)<250'],
  holding: ['p(99.9)<500'],
  joining: ['p(99)<1000'],
  paying: ['p(99)<1000'],
}

// README's pass criteria, on the held phase only. `routes` maps a route to its target in TARGETS.
export function thresholds(routes) {
  const all = {
    // Untagged: k6 puts no scenario tag on a drop, so a tagged threshold would pass with no data.
    dropped_iterations: ['count==0'],
    'http_req_failed{phase:hold}': ['rate<0.001'],
    'checks{phase:hold}': ['rate>0.999'],
    'http_reqs{phase:hold}': ['count>0'],
  }
  for (const [route, target] of Object.entries(routes)) {
    all[`http_req_duration{phase:hold,route:${route}}`] = TARGETS[target]
  }
  return all
}
