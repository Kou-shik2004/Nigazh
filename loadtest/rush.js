// The queue rush and the live seat map under load (3.8, 3.3, 3.10; standard 14). Show 13 has a queue whose booking
// opens at OPEN_AT_MS (rush-prepare.sh); Show 14 is another Show under a light load (rush isolation). Run by rush.sh.
//
// COUNTDOWN Buyers (1,500) join before the opening, 70% of them in the last BURST_S seconds (20). The first 40 are
// scripted bots that click first. AFTER_RATE (5) a second arrive after the opening, for AFTER_FOR seconds (120).
// WATCHERS (2,000) keep the seat map stream open. Every NO_PAY_EVERY-th (40th) countdown Buyer never pays, so
// Reservations run out. The run ends RUN_AFTER seconds (420) after the opening: past the 5 minutes a Reservation
// lasts. SPACE and JOIN_CAP are the app's settings, set by LOADTEST_SPACE_INSIDE and LOADTEST_JOIN_CAP.
import exec from 'k6/execution'
import http from 'k6/http'
import { sleep } from 'k6'
import { Counter, Trend } from 'k6/metrics'

import { blockId, call, judge, pay } from './lib/book.js'
import { BASE, BUYERS, WORDS, oneOf, showId } from './lib/client.js'
import { request } from './lib/journey.js'
import { follow } from './lib/stream.js'

const ALONE = __ENV.ONLY === 'isolation'
const COUNTDOWN = Number(__ENV.COUNTDOWN || 1500)
const BURST_S = Number(__ENV.BURST_S || 20)
const AFTER_RATE = Number(__ENV.AFTER_RATE || 5)
const AFTER_FOR = Number(__ENV.AFTER_FOR || 120)
const WATCHERS = Number(__ENV.WATCHERS || 2000)
const NO_PAY_EVERY = Number(__ENV.NO_PAY_EVERY || 40)
const RUN_AFTER = Number(__ENV.RUN_AFTER || 420)
const ISOLATION_FOR = Number(__ENV.ISOLATION_FOR || 180)
const BOTS = 40
const RESERVATION_MS = 300000

const SHOW = showId(13)
const OTHER = showId(14)
const OPEN_AT = ALONE ? Date.now() + 5000 : Number(__ENV.OPEN_AT_MS)
const END_AT = OPEN_AT + RUN_AFTER * 1000
const until = (at) => Math.max(1, Math.round((at - Date.now()) / 1000))

const mapDelay = new Trend('map_delay', true)
const seatReturn = new Trend('seat_return', true)
const admitWait = new Trend('admit_wait', true)
const admittedCount = new Counter('admitted')
const neverAdmitted = new Counter('never_admitted')
const soldOut = new Counter('sold_out')
const botOk = new Counter('bot_ok')
const botWrong = new Counter('bot_wrong')

const isolationStart = Math.max(0, until(OPEN_AT) - 10)
const isolation = (name, rate, fn) => ({
  executor: 'constant-arrival-rate',
  exec: fn,
  rate,
  timeUnit: '1s',
  duration: `${ISOLATION_FOR}s`,
  startTime: `${isolationStart}s`,
  preAllocatedVUs: 10 * rate,
  tags: { phase: 'hold' },
})

const scenarios = {
  isoReads: isolation('isoReads', 10, 'otherReads'),
  isoSearch: isolation('isoSearch', 5, 'otherSearch'),
  isoWrites: isolation('isoWrites', 2, 'otherReserve'),
}
if (!ALONE) {
  const once = (vus, fn, startTime = 0) => ({
    executor: 'per-vu-iterations',
    exec: fn,
    vus,
    iterations: 1,
    startTime: `${startTime}s`,
    maxDuration: `${until(END_AT) - startTime}s`,
    gracefulStop: '5s',
  })
  Object.assign(scenarios, {
    countdown: once(COUNTDOWN, 'countdownBuyer'),
    watchers: once(WATCHERS, 'watcher'),
    refusals: once(1, 'refusals', 5),
    after: {
      executor: 'constant-arrival-rate',
      exec: 'laterBuyer',
      rate: AFTER_RATE,
      timeUnit: '1s',
      duration: `${AFTER_FOR}s`,
      startTime: `${until(OPEN_AT) + 2}s`,
      preAllocatedVUs: AFTER_RATE * AFTER_FOR + AFTER_RATE,
      gracefulStop: `${RUN_AFTER - AFTER_FOR}s`,
    },
  })
  // k6 refuses a scenario with no virtual users.
  if (WATCHERS === 0) delete scenarios.watchers
}

const isolationThresholds = {
  'http_req_duration{route:iso-show}': ['p(95)<300', 'p(99)<1000'],
  'http_req_duration{route:iso-browse}': ['p(95)<300', 'p(99)<1000'],
  'http_req_duration{route:iso-search}': ['p(95)<500', 'p(99)<1000'],
  'http_req_duration{route:iso-reserve}': ['p(95)<500', 'p(99)<1500'],
  'http_req_duration{route:iso-release}': ['p(95)<500', 'p(99)<1500'],
  'http_req_failed{phase:hold}': ['rate<0.001'],
  'checks{phase:hold}': ['rate>0.999'],
  dropped_iterations: ['count==0'],
}
const rushThresholds = {
  'http_req_duration{route:join,when:countdown}': ['p(95)<300', 'p(99)<1000'],
  'http_req_duration{route:join,when:open}': ['p(95)<300', 'p(99)<1000'],
  'http_req_duration{route:reserve}': ['p(95)<500', 'p(99)<1500'],
  'http_req_duration{route:start-payment}': ['p(95)<500', 'p(99)<1500'],
  map_delay: ['p(95)<1000'],
  seat_return: ['p(95)<5000'],
  time_to_paid: ['p(95)<10000'],
  http_req_failed: ['rate<0.001'],
  server_errors: ['count==0'],
  never_admitted: ['count==0'],
  bot_wrong: ['count==0'],
  'bot_ok{case:no_pass}': ['count==10'],
  'bot_ok{case:too_fast}': ['count==10'],
  'bot_ok{case:data_center}': ['count==10'],
  'bot_ok{case:third_account}': ['count==1'],
  'bot_ok{case:bad_captcha}': ['count==1'],
  'bot_ok{case:repeat_join}': ['count==1'],
  'bot_ok{case:unpaid_cap}': ['count==1'],
}

export const options = {
  summaryTrendStats: ['med', 'p(95)', 'p(99)', 'max'],
  scenarios,
  thresholds: ALONE ? isolationThresholds : Object.assign({}, isolationThresholds, rushThresholds),
}

// One bot case: `wanted` is the status and the error code it must get.
function expect(name, response, status, code = null) {
  const got = code === null || response.json('code') === code
  if (response.status === status && got) return true
  botWrong.add(1, { case: name })
  console.warn(`bot ${name}: ${response.status} ${response.body}`)
  return false
}

// The Show page gives a browser its device cookie (3.9). Each Buyer is its own browser, but one virtual user may play
// several: its cookie jar (which keeps `Secure` cookies for 127.0.0.1) is emptied, and the cookie is sent by hand.
function device(buyer, show = SHOW) {
  http.cookieJar().clear(`${BASE}/`)
  const response = http.request(...call(buyer, 'GET', 'show', `/shows/${show}`, [200]))
  http.cookieJar().clear(`${BASE}/`)
  const cookie = response.cookies['__Host-device']
  return cookie ? `__Host-device=${cookie[0].value}` : ''
}

// Joins are tagged by when they were sent: the countdown's are judged apart from those that meet the sale's own load.
function join(buyer, cookie, statuses = [200, 201], captcha = 'ok') {
  const request = call(buyer, 'POST', 'join', `/shows/${SHOW}/queue-entries`, statuses, null, {
    'Captcha-Token': captcha,
    Cookie: cookie,
  })
  request[3].tags.when = Date.now() < OPEN_AT ? 'countdown' : 'open'
  return http.request(...request)
}

function reserve(buyer, cookie, pass, statuses, extra = {}) {
  const headers = Object.assign({ Cookie: cookie }, pass ? { 'Queue-Pass': pass } : {}, extra)
  const body = JSON.stringify({ blockId: blockId(13, oneOf(5) - 1), count: 2 })
  return http.request(
    ...call(buyer, 'PUT', 'reserve', `/shows/${SHOW}/reservation`, statuses, body, headers),
  )
}

// Waits on the place stream for the pass, joining again if the app says the place is gone.
function waitForPass(buyer, cookie) {
  let pass = null
  const started = Date.now()
  const stop = () => pass !== null || Date.now() > END_AT - 30000
  while (!stop()) {
    const gone = follow(
      buyer,
      cookie,
      'queue-stream',
      `/shows/${SHOW}/queue-entries/me/stream`,
      stop,
      (event) => {
        if (event.name !== 'admitted') return false
        pass = JSON.parse(event.data).pass
        return true
      },
    )
    if (gone === 404 && !judge(join(buyer, cookie), 'join', [200, 201])) break
  }
  if (pass === null) {
    neverAdmitted.add(1)
    return null
  }
  admittedCount.add(1)
  admitWait.add(Date.now() - started)
  return pass
}

// From a place in the queue to a paid Booking: the pass, a person's 3 to 20 s picking Seats, reserve, pay.
function book(buyer, cookie, { pays = true, bot = -1 } = {}) {
  const pass = waitForPass(buyer, cookie)
  if (pass === null) return
  if (bot >= 0 && bot < 10) {
    // Reserving the moment the pass arrives.
    const fast = reserve(buyer, cookie, pass, [403])
    if (expect('too_fast', fast, 403, 'CAPTCHA_REQUIRED')) botOk.add(1, { case: 'too_fast' })
  } else if (bot >= 10 && bot < 20) {
    sleep(5)
    // From a network on the shipped data-center list (1.12.0.0/14).
    const rented = reserve(buyer, cookie, pass, [403], {
      'CloudFront-Viewer-Address': `1.12.${bot}.1:40000`,
    })
    if (expect('data_center', rented, 403, 'CAPTCHA_REQUIRED')) botOk.add(1, { case: 'data_center' })
  } else if (bot >= 20 && bot < 30) {
    const skipping = reserve(buyer, cookie, null, [403])
    if (expect('no_pass', skipping, 403, 'QUEUE_PASS_REQUIRED')) botOk.add(1, { case: 'no_pass' })
  }
  sleep(3 + 17 * Math.random())
  const held = reserve(buyer, cookie, pass, [200, 409])
  if (held.status === 409 && held.json('code') === 'SEAT_TAKEN') return soldOut.add(1)
  if (!judge(held, 'reserve', [200])) return
  if (pays) pay(buyer, SHOW)
}

export function countdownBuyer() {
  const turn = exec.scenario.iterationInTest
  const bot = turn < BOTS
  const buyer = bot ? 40001 + turn : 1 + turn
  // Bots join the moment the run starts; people spread over the countdown, most near its end.
  const burst = OPEN_AT - BURST_S * 1000
  let at = Date.now()
  if (!bot) {
    at =
      Math.random() < 0.3
        ? at + Math.random() * Math.max(0, burst - at)
        : burst + Math.random() * (BURST_S - 1) * 1000
  }
  // People are on the countdown page before they press join; a bot does both at once.
  if (!bot) sleep((Math.random() * Math.max(0, Math.min(at, burst) - Date.now())) / 1000)
  const cookie = device(buyer)
  sleep(Math.max(0, at - Date.now()) / 1000)
  if (!judge(join(buyer, cookie), 'join', [200, 201])) return
  book(buyer, cookie, { pays: bot || turn % NO_PAY_EVERY !== 0, bot: bot ? turn : -1 })
}

export function laterBuyer() {
  const buyer = 10001 + exec.scenario.iterationInTest
  const cookie = device(buyer)
  if (!judge(join(buyer, cookie), 'join', [200, 201])) return
  book(buyer, cookie)
}

// The seat map open from the countdown to the end. A Seat's end time is the store's clock plus the Reservation's 5
// minutes (the store is on this host), so the delay is: now, less that time. A Seat that comes back after its end
// time ran out of time, and was not released.
export function watcher() {
  const buyer = 20001 + exec.scenario.iterationInTest
  const path = `/shows/${SHOW}/seat-map`
  const read = () => http.request(...call(buyer, 'GET', 'seat-map', path, [200]))
  const ends = {}
  sleep(Math.random() * Math.max(1, until(OPEN_AT) - 30))
  read()
  follow(
    buyer,
    '',
    'map-stream',
    `${path}/stream`,
    () => Date.now() > END_AT - 15000,
    (event) => {
      if (event.name !== 'seats') return false
      const now = Date.now()
      const change = JSON.parse(event.data)
      let newest = 0
      for (const [seat, end] of change.reserved) {
        ends[seat] = end
        newest = Math.max(newest, end)
      }
      if (newest) mapDelay.add(now - (newest - RESERVATION_MS))
      let latest = 0
      for (const seat of change.available) {
        if (ends[seat] !== undefined && now >= ends[seat]) latest = Math.max(latest, ends[seat])
        delete ends[seat]
      }
      if (latest) seatReturn.add(now - latest)
      return false
    },
    read,
  )
}

// The refusals that need no turn in the queue (3.8, 3.9, 3.10).
export function refusals() {
  const shared = device(41001)
  join(41001, shared)
  join(41002, shared)
  if (expect('third_account', join(41003, shared, [409]), 409, 'DEVICE_LIMIT_REACHED')) {
    botOk.add(1, { case: 'third_account' })
  }
  if (expect('bad_captcha', join(41004, device(41004), [400], 'fail'), 400, 'CAPTCHA_FAILED')) {
    botOk.add(1, { case: 'bad_captcha' })
  }
  const own = device(41005)
  const statuses = []
  for (let i = 0; i < 11; i++) statuses.push(join(41005, own, [200, 201, 429]).status)
  if (statuses.join() === [201, ...Array(9).fill(200), 429].join()) botOk.add(1, { case: 'repeat_join' })
  else {
    botWrong.add(1, { case: 'repeat_join' })
    console.warn(`bot repeat_join: ${statuses}`)
  }
  // Grab and release, on the other Show: the fourth try after three unpaid ends is refused.
  const path = `/shows/${OTHER}/reservation`
  const body = JSON.stringify({ blockId: blockId(14, 4), count: 2 })
  for (let i = 0; i < 3; i++) {
    judge(http.request(...call(41006, 'PUT', 'grab', path, [200], body)), 'grab', [200])
    judge(http.request(...call(41006, 'DELETE', 'grab', path, [204])), 'grab', [204])
  }
  const fourth = http.request(...call(41006, 'PUT', 'grab', path, [409], body))
  if (expect('unpaid_cap', fourth, 409, 'UNPAID_LIMIT_REACHED')) botOk.add(1, { case: 'unpaid_cap' })
}

export function otherReads() {
  const buyer = 45001 + (exec.scenario.iterationInTest % 2000)
  if (Math.random() < 0.5) request(buyer, 'GET', 'iso-browse', `/shows?page=${oneOf(5)}`, [200])
  else request(buyer, 'GET', 'iso-show', `/shows/${OTHER}`, [200])
}

export function otherSearch() {
  request(oneOf(BUYERS), 'GET', 'iso-search', `/shows?text=${WORDS[oneOf(WORDS.length) - 1]}`, [200])
}

// Reserve and release at once, one account after another: a release counts as unpaid, and 3 block an account.
export function otherReserve() {
  const buyer = 47001 + (exec.scenario.iterationInTest % 2000)
  const path = `/shows/${OTHER}/reservation`
  const body = JSON.stringify({ blockId: blockId(14, oneOf(4) - 1), count: 2 })
  const held = request(buyer, 'PUT', 'iso-reserve', path, [200], body)
  if (held.status === 200) request(buyer, 'DELETE', 'iso-release', path, [204])
}
