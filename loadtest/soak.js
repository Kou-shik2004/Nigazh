// The soak run: for HOLD (4 h), every request the earlier runs found a maximum for, each at 75% of it, so a slow leak
// on any of those paths has time to show. Run with soak.sh.
import { sleep } from 'k6'
import exec from 'k6/execution'

import { blockId } from './lib/book.js'
import { BUYERS, oneOf, showId } from './lib/client.js'
import { request, thresholds, warmedUp } from './lib/journey.js'
import { follow } from './lib/stream.js'
import { buyer, other, searcher } from './mixed.js'
import { buyer as purchase } from './write.js'

export { buyer, other, purchase, searcher }

const HOLD = __ENV.HOLD || '4h'
const WARMUP_MS = 30000
const seconds = (text) => Number(text.slice(0, -1)) * { s: 1, m: 60, h: 3600 }[text.slice(-1)]
const HOLD_MS = seconds(HOLD) * 1000
// 75% of: 83 arrivals, 50 reservations and 20 searches a second (the mixed run), 10 other reads a second, 1 purchase a
// second (the write run, with the app's own 2 settle tasks).
const RATES = { reads: 62, writes: 38, search: 15, others: 8 }
const PURCHASES_IN_4S = 3
// Open seat maps: no maximum to take 75% of. Few enough to leave the copies' CPU alone, closed and opened again so
// that connections come and go.
const STREAMS = Number(__ENV.STREAMS || 200)
// The hold in 4 parts, each judged on its own: a late slowdown must not hide in the whole run's percentile.
const PARTS = [1, 2, 3, 4]

const routes = {
  show: [300, 1000],
  'seat-map': [300, 1000],
  unknown: [300, 1000],
  browse: [300, 1000],
  'other-show': [300, 1000],
  search: [500, 1000],
  reserve: [500, 1500],
  release: [500, 1500],
  'start-payment': [500, 1500],
  'checkout-result': [500, 1500],
}

const judged = Object.assign(thresholds(routes), {
  server_errors: ['count==0'],
  not_paid: ['count==0'],
  streams_refused: ['count==0'],
  'paid{phase:hold}': ['count>0'],
  'time_to_paid{phase:hold}': ['p(95)<5000', 'p(99)<10000'],
})
for (const part of PARTS) {
  judged[`http_req_failed{phase:hold,part:${part}}`] = ['rate<0.001']
  for (const [route, [p95, p99]] of Object.entries(routes)) {
    judged[`http_req_duration{phase:hold,route:${route},part:${part}}`] = [`p(95)<${p95}`, `p(99)<${p99}`]
  }
}

export const options = {
  discardResponseBodies: true,
  summaryTrendStats: ['med', 'p(95)', 'p(99)', 'max'],
  scenarios: Object.assign(
    warmedUp('reads', RATES.reads, 'reading'),
    warmedUp('writes', RATES.writes, 'reserving'),
    warmedUp('search', RATES.search, 'searching'),
    warmedUp('others', RATES.others, 'browsing'),
    {
      // Named `write` as in write.js, which gives each iteration its own account.
      write: {
        executor: 'constant-arrival-rate',
        exec: 'purchasing',
        rate: PURCHASES_IN_4S,
        timeUnit: '4s',
        duration: HOLD,
        startTime: '30s',
        preAllocatedVUs: 100,
        gracefulStop: '60s',
        tags: { phase: 'hold' },
      },
      watchers: { executor: 'constant-vus', exec: 'watching', vus: STREAMS, duration: HOLD, startTime: '30s' },
    },
  ),
  thresholds: judged,
}
// journey.js reads HOLD from the environment with its own default, so the held scenarios get this run's length.
for (const scenario of Object.values(options.scenarios)) {
  if (scenario.executor === 'constant-arrival-rate') scenario.duration = HOLD
}

function markPart() {
  const held = Math.max(0, exec.instance.currentTestRunDuration - WARMUP_MS)
  exec.vu.metrics.tags.part = String(Math.min(PARTS.length, 1 + Math.floor((held * PARTS.length) / HOLD_MS)))
}

export function reading() {
  markPart()
  buyer()
}

export function searching() {
  markPart()
  searcher()
}

export function browsing() {
  markPart()
  other()
}

export function purchasing() {
  markPart()
  purchase()
}

// Reserve 2 Seats, then let them go. Not mixed.js's reserver: each release counts as unpaid and gives the count its
// 30 minutes again (release.lua), so an account must wait longer than that before it releases on the same Show. The
// accounts go round in about 22 minutes, taking Show 1 and Show 15 in turn: 44 minutes for each.
export function reserving() {
  markPart()
  const turn = exec.scenario.iterationInTest
  const warm = exec.scenario.name === 'writes-warmup'
  const account = 1 + (((warm ? BUYERS / 2 : 0) + turn) % BUYERS)
  const show = (turn + Math.floor(turn / BUYERS)) % 2 === 0 ? 1 : 15
  const path = `/shows/${showId(show)}/reservation`
  const body = JSON.stringify({ blockId: blockId(show, oneOf(5) - 1), count: 2 })
  const held = request(account, 'PUT', 'reserve', path, [200, 409], body)
  if (held.status === 200) request(account, 'DELETE', 'release', path, [204])
}

// A Buyer on the sale Show's seat map for 2 to 10 minutes, then gone. The first ones arrive over a minute: 200 opening
// at one instant made every route slow for the first seconds of a trial.
export function watching() {
  if (exec.vu.iterationInScenario === 0) sleep(60 * Math.random())
  markPart()
  const watcher = oneOf(BUYERS)
  const path = `/shows/${showId(1)}/seat-map`
  const leaves = Math.min(Date.now() + (120 + 480 * Math.random()) * 1000, endsAt())
  request(watcher, 'GET', 'seat-map', path, [200])
  follow(watcher, '', 'map-stream', `${path}/stream`, () => Date.now() >= leaves, () => false)
}

const endsAt = () => Date.now() + WARMUP_MS + HOLD_MS - exec.instance.currentTestRunDuration
