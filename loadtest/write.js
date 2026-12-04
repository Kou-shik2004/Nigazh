// The write path alone: RATE Buyers a second each buy 2 Seats side by side (best available) in Shows
// 2 to 11. Run with FAKE_OUTSIDE=1, after reset.sh; verify.sh after it.
import http from 'k6/http'
import exec from 'k6/execution'

import { blockId, call, judge, pay } from './lib/book.js'
import { BUYERS, oneOf, showId } from './lib/client.js'
import { HOLD, TARGETS, warmedUp } from './lib/journey.js'

const RATE = Number(__ENV.RATE || 1)

const scenarios = warmedUp('write', RATE, 'buyer')
// A purchase waits for its settle, so an iteration lasts far longer than a page read.
for (const scenario of Object.values(scenarios)) {
  scenario.preAllocatedVUs = Math.min(50 * RATE, 3000) + 10
  scenario.gracefulStop = '60s'
}

export const options = {
  summaryTrendStats: ['med', 'p(95)', 'p(99)', 'max'],
  scenarios,
  thresholds: {
    dropped_iterations: ['count==0'],
    'http_req_failed{phase:hold}': ['rate<0.001'],
    server_errors: ['count==0'],
    not_paid: ['count==0'],
    'paid{phase:hold}': ['count>0'],
    'http_req_duration{phase:hold,route:reserve}': TARGETS.holding,
    'http_req_duration{phase:hold,route:start-payment}': TARGETS.paying,
    'http_req_duration{phase:hold,route:checkout-result}': TARGETS.paying,
    'http_req_duration{phase:hold,route:read-payment}': TARGETS.pages,
    'time_to_paid{phase:hold}': ['p(95)<5000', 'p(99)<10000'],
  },
}

export function buyer() {
  // Buyers in turn, from both scenarios together, so no account buys twice in a run.
  const warm = exec.scenario.name === 'write-warmup'
  const who = 1 + (((warm ? BUYERS / 2 : 0) + exec.scenario.iterationInTest) % BUYERS)
  const show = 2 + (exec.scenario.iterationInTest % 10)
  const body = JSON.stringify({ blockId: blockId(show, oneOf(5) - 1), count: 2 })
  const held = http.request(
    ...call(who, 'PUT', 'reserve', `/shows/${showId(show)}/reservation`, [200], body),
  )
  if (judge(held, 'reserve', [200])) pay(who, showId(show))
}
