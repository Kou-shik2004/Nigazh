// The load under a failure run (standard 14, 3.13): the soak's mix at SCALE (0.5) of its rates, so about 37% of the
// maximum, and a queued Show (Show 13, small space inside) whose Buyers wait, are let in, and pay. It has no pass criteria: a part is broken on
// purpose, and probe.py records what each route answers. Run with failures.sh.
import { sleep } from 'k6'
import exec from 'k6/execution'
import http from 'k6/http'
import { Counter } from 'k6/metrics'

import { blockId, call, judge, pay } from './lib/book.js'
import { BASE, oneOf, showId } from './lib/client.js'
import { follow } from './lib/stream.js'
import { buyer, other, searcher } from './mixed.js'
import { reserving, watching } from './soak.js'
import { buyer as purchase } from './write.js'

export { buyer, other, purchase, reserving, searcher, watching }

// Seconds from the start of k6 to the end of the run (failure-prepare.sh works it out).
const RUN_FOR = Number(__ENV.RUN_FOR)
const OPEN_AT = Number(__ENV.OPEN_AT_MS)
const END_AT = OPEN_AT + Number(__ENV.AFTER_OPEN) * 1000
// Buyers who join the queued Show before it opens, and the arrivals a second after.
// The soak's own mix with 800 queued Buyers held both app copies at 103% CPU with nothing broken (1 Dec): a failure
// run must start from a state that passes, or it measures the overload and not the failure.
const SCALE = Number(__ENV.SCALE || 0.5)
const QUEUED = 300
const LATER = 2
// The queued Buyers' accounts start here: above the ones probe.py uses, below the purchases' warm half.
const FIRST_QUEUED = 10000

const events = new Counter('queue_events')

// Ramped over 20 s from 1: fresh app copies with an empty cache take a full rate badly.
const steady = (exec, full, timeUnit = '1s', vus = 4 * full + 50) => ({
  executor: 'ramping-arrival-rate',
  exec,
  startRate: 1,
  timeUnit,
  stages: [
    { target: Math.max(1, Math.round(SCALE * full)), duration: '20s' },
    { target: Math.max(1, Math.round(SCALE * full)), duration: `${RUN_FOR - 20}s` },
  ],
  // A hung part holds a request for 30 s: enough virtual users to keep arriving, up to a limit.
  preAllocatedVUs: vus,
  maxVUs: Math.max(vus, 1500),
  gracefulStop: '35s',
})

export const options = {
  discardResponseBodies: true,
  summaryTrendStats: ['med', 'p(95)', 'p(99)', 'max'],
  scenarios: {
    reads: steady('buyer', 62),
    writes: steady('reserving', 38),
    search: steady('searcher', 15),
    others: steady('other', 8),
    // Named `write` as in write.js, which gives each iteration its own account.
    write: steady('purchase', 3, '4s', 100),
    watchers: { executor: 'constant-vus', exec: 'watching', vus: 100, duration: `${RUN_FOR}s` },
    countdown: {
      executor: 'per-vu-iterations',
      exec: 'countdownBuyer',
      vus: QUEUED,
      iterations: 1,
      maxDuration: `${RUN_FOR}s`,
      gracefulStop: '5s',
    },
    later: {
      executor: 'constant-arrival-rate',
      exec: 'laterBuyer',
      rate: LATER,
      timeUnit: '1s',
      startTime: `${Math.ceil((OPEN_AT - Date.now()) / 1000)}s`,
      duration: `${Number(__ENV.AFTER_OPEN)}s`,
      preAllocatedVUs: LATER * Number(__ENV.AFTER_OPEN) + LATER,
      gracefulStop: '5s',
    },
  },
}

// The Show page gives a browser its device cookie (3.9); a virtual user keeps none of its own.
function device(account) {
  http.cookieJar().clear(`${BASE}/`)
  const response = http.request(...call(account, 'GET', 'show', `/shows/${showId(13)}`, [200]))
  http.cookieJar().clear(`${BASE}/`)
  const cookie = response.cookies && response.cookies['__Host-device']
  return cookie ? `__Host-device=${cookie[0].value}` : ''
}

const join = (account, cookie) =>
  http.request(
    ...call(account, 'POST', 'join', `/shows/${showId(13)}/queue-entries`, [200, 201], null, {
      'Captcha-Token': 'ok',
      Cookie: cookie,
    }),
  )

// A Buyer in the queue: joins (again every 5 s while refused, as a person would), waits on the place stream, joins
// again when the app says the place is gone, and once let in reserves and pays, which frees the space.
function queued(account) {
  const cookie = device(account)
  const over = () => Date.now() > END_AT - 10000
  while (!over() && !judge(join(account, cookie), 'join', [200, 201])) sleep(5)
  let pass = null
  while (pass === null && !over()) {
    const gone = follow(
      account,
      cookie,
      'queue-stream',
      `/shows/${showId(13)}/queue-entries/me/stream`,
      () => pass !== null || over(),
      (event) => {
        if (event.name === 'paused' || event.name === 'resumed') {
          const reason = JSON.parse(event.data).reason
          events.add(1, { event: event.name, reason })
          // Every 50th Buyer says so, for the times.
          if (account % 50 === 0) console.log(`queue ${event.name} ${reason} account=${account}`)
        }
        if (event.name !== 'admitted') return false
        pass = JSON.parse(event.data).pass
        return true
      },
    )
    if (gone === 404) {
      events.add(1, { event: 'rejoined' })
      while (!over() && !judge(join(account, cookie), 'join', [200, 201])) sleep(5)
    }
  }
  if (pass === null) return
  events.add(1, { event: 'admitted' })
  sleep(3 + 7 * Math.random())
  const body = JSON.stringify({ blockId: blockId(13, oneOf(5) - 1), count: 2 })
  const held = http.request(
    ...call(account, 'PUT', 'reserve', `/shows/${showId(13)}/reservation`, [200, 409], body, {
      Cookie: cookie,
      'Queue-Pass': pass,
    }),
  )
  if (held.status === 200) pay(account, showId(13))
}

export function countdownBuyer() {
  // Joins spread over 30 s, under the join cap of 100 a second.
  sleep(30 * Math.random())
  queued(FIRST_QUEUED + exec.scenario.iterationInTest)
}

export function laterBuyer() {
  queued(FIRST_QUEUED + 5000 + exec.scenario.iterationInTest)
}
