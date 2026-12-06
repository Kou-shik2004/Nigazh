// The demo run (V1.1 ticket 10): 10,000 Buyers rush Show 1001's queue (15,000 Seats, demo-seed.sql), whose booking
// opens at OPEN_AT_MS (demo-prepare.sh), while a real Buyer joins the same queue in a browser. Run by demo.sh, which
// also runs it for the size step (demo-size.sh).
//
// COUNTDOWN Buyers (5,000) join before the opening, 70% of them in its last BURST_S seconds (60); AFTER more (5,000)
// arrive evenly over the AFTER_FOR seconds (120) after it. Each Buyer let in reads the seat map, picks for 3 to 20 s,
// reserves 1 to 4 Seats in one Block (another Block when that one is full), and pays; every NO_PAY_EVERY-th (40th)
// never pays, so its Seats come back on the map. The countdown Buyers want about 12,500 Seats, so everyone who joins in
// the countdown gets Seats; the later ones sell the rest out. The run ends RUN_AFTER seconds (720) after the opening:
// past the 5 minutes a Reservation lasts.
//
// WATCHERS (500) keep the seat map's live stream open, as the browsers of the Buyers picking at that moment do, and
// measure its delay. A browser shows the map only while its Buyer picks, so about the let-in rate times 11.5 s of
// picking are open at once: 500 is a let-in of about 43 a second, 10,000 Buyers in 4 minutes. The rush run's 2,000
// sent 12,474 messages a second to the 8 copies' maps and saturated them (the size step, 6 Dec). They are apart from the Buyers because k6 runs no timer while a stream is open (tried 6 Dec: a 3 s
// `setTimeout` fired at 40 s): a Buyer holding the stream could end its picking only at a message, and the opening's
// first quiet 15 s ended every pick at the same ping (the trial run: 72 payment starts in one second).
import exec from 'k6/execution'
import http from 'k6/http'
import { sleep } from 'k6'
import { Counter, Trend } from 'k6/metrics'

import { blockId, call, judge, pay } from './lib/book.js'
import { BASE, showId } from './lib/client.js'
import { TARGETS } from './lib/journey.js'
import { follow } from './lib/stream.js'

const COUNTDOWN = Number(__ENV.COUNTDOWN || 5000)
const BURST_S = Number(__ENV.BURST_S || 60)
const AFTER = Number(__ENV.AFTER || 5000)
const AFTER_FOR = Number(__ENV.AFTER_FOR || 120)
const NO_PAY_EVERY = Number(__ENV.NO_PAY_EVERY || 40)
// 12 minutes: at the size step's pick (about 10 let-ins a second) the map sells out in about 10.
const RUN_AFTER = Number(__ENV.RUN_AFTER || 720)
const BLOCKS = 6
const RESERVATION_MS = 300000
// Buyers 1 to 5,000 join in the countdown, 25,001 on later: each its own account and device (seed.sql has 50,000).
const LATER_FROM = 25001
const WATCHERS = Number(__ENV.WATCHERS || 500)
const WATCHERS_FROM = 30001

const N = 1001
const SHOW = showId(N)
const OPEN_AT = Number(__ENV.OPEN_AT_MS)
const END_AT = OPEN_AT + RUN_AFTER * 1000
const until = (at) => Math.max(1, Math.round((at - Date.now()) / 1000))

const mapDelay = new Trend('map_delay', true)
const seatReturn = new Trend('seat_return', true)
const admitWait = new Trend('admit_wait', true)
const admittedCount = new Counter('admitted')
const neverAdmitted = new Counter('never_admitted')
const joinBusy = new Counter('join_busy')
const soldOut = new Counter('sold_out')
const seatsHeld = new Counter('seats_held')

export const options = {
  summaryTrendStats: ['med', 'p(95)', 'p(99)', 'p(99.9)', 'max'],
  scenarios: {
    countdown: {
      executor: 'per-vu-iterations',
      exec: 'countdownBuyer',
      vus: COUNTDOWN,
      iterations: 1,
      maxDuration: `${until(END_AT)}s`,
      gracefulStop: '5s',
    },
    after: {
      executor: 'constant-arrival-rate',
      exec: 'laterBuyer',
      // AFTER Buyers, evenly over AFTER_FOR seconds.
      rate: AFTER,
      timeUnit: `${AFTER_FOR}s`,
      duration: `${AFTER_FOR}s`,
      startTime: `${until(OPEN_AT) + 2}s`,
      // One more than AFTER: the even rate starts an iteration at each end, and one with no virtual user is dropped.
      preAllocatedVUs: AFTER + 1,
      gracefulStop: `${RUN_AFTER - AFTER_FOR}s`,
    },
    watchers: {
      executor: 'per-vu-iterations',
      exec: 'watcher',
      vus: WATCHERS,
      iterations: 1,
      maxDuration: `${until(END_AT)}s`,
      gracefulStop: '5s',
    },
  },
  thresholds: {
    'http_req_duration{route:join,when:countdown}': TARGETS.joining,
    'http_req_duration{route:join,when:open}': TARGETS.joining,
    'http_req_duration{route:seat-map}': TARGETS.pages,
    'http_req_duration{route:reserve}': TARGETS.holding,
    'http_req_duration{route:start-payment}': TARGETS.paying,
    map_delay: ['p(95)<1000'],
    seat_return: ['p(95)<5000'],
    time_to_paid: ['p(95)<10000'],
    http_req_failed: ['rate<0.001'],
    server_errors: ['count==0'],
    // Everyone who joined in the countdown is let in; later Buyers may meet a sold-out Show.
    'never_admitted{when:countdown}': ['count==0'],
    dropped_iterations: ['count==0'],
  },
}

// The Show page gives a browser its device cookie (3.9). One virtual user is one Buyer, but its cookie jar (which keeps
// `Secure` cookies for 127.0.0.1) is emptied, and the cookie is sent by hand, as rush.js does.
// The seat map's and the Show page's bodies are dropped (`responseType: 'none'`): nothing reads them, and k6 took
// about 10 GB with 12,000 virtual users in the size step (6 Dec), each keeping a 15,000-Seat map as text.
function bodiless(request) {
  request[3].responseType = 'none'
  return request
}

function device(buyer) {
  http.cookieJar().clear(`${BASE}/`)
  const response = http.request(...bodiless(call(buyer, 'GET', 'show', `/shows/${SHOW}`, [200])))
  http.cookieJar().clear(`${BASE}/`)
  const cookie = response.cookies['__Host-device']
  return cookie ? `__Host-device=${cookie[0].value}` : ''
}

// A join refused by the global cap (503 `SERVICE_BUSY`, 3.9) is pressed again after 1 to 3 s, as a person would: the
// page does not retry by itself. Joins are tagged by when they were sent.
function join(buyer, cookie) {
  for (;;) {
    const request = call(buyer, 'POST', 'join', `/shows/${SHOW}/queue-entries`, [200, 201, 503], null, {
      'Captcha-Token': 'ok',
      Cookie: cookie,
    })
    request[3].tags.when = Date.now() < OPEN_AT ? 'countdown' : 'open'
    const response = http.request(...request)
    if (response.status !== 503 || response.json('code') !== 'SERVICE_BUSY') {
      return judge(response, 'join', [200, 201])
    }
    joinBusy.add(1)
    if (Date.now() > END_AT - 60000) return false
    sleep(1 + 2 * Math.random())
  }
}

// Waits on the place stream for the pass, joining again if the app says the place is gone.
function waitForPass(buyer, cookie, when) {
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
    if (gone === 404 && !join(buyer, cookie)) break
  }
  if (pass === null) {
    neverAdmitted.add(1, { when })
    return null
  }
  admittedCount.add(1, { when })
  admitWait.add(Date.now() - started, { when })
  return pass
}

// The seat map, then the picking: 3 to 20 s.
function pick(buyer) {
  http.request(...bodiless(call(buyer, 'GET', 'seat-map', `/shows/${SHOW}/seat-map`, [200])))
  sleep(3 + 17 * Math.random())
}

// 1 to 4 Seats in a random Block, then each other Block in turn. A Block with Seats left but not that many side by side
// (409 `NO_SEATS_TOGETHER`) gets one Seat instead, as a person would pick a single; a full one (`SEAT_TAKEN`) is left.
// At most 9 tries: an account may reserve 10 times a minute (3.9). In the size step a Buyer stopped at the first
// `NO_SEATS_TOGETHER` (917 of them) and held its place inside for the pass's 5 minutes.
function reserve(buyer, cookie, pass) {
  const wanted = 1 + Math.floor(Math.random() * 4)
  const first = Math.floor(Math.random() * BLOCKS)
  let tries = 0
  for (let i = 0; i < BLOCKS && tries < 9; i++) {
    const block = blockId(N, (first + i) % BLOCKS)
    for (const count of wanted > 1 ? [wanted, 1] : [1]) {
      if (tries >= 9) break
      tries += 1
      const body = JSON.stringify({ blockId: block, count })
      const held = http.request(
        ...call(buyer, 'PUT', 'reserve', `/shows/${SHOW}/reservation`, [200, 409], body, {
          Cookie: cookie,
          'Queue-Pass': pass,
        }),
      )
      const code = held.status === 409 ? held.json('code') : null
      if (code === 'SEAT_TAKEN') break
      if (code === 'NO_SEATS_TOGETHER') continue
      if (!judge(held, 'reserve', [200])) return false
      seatsHeld.add(count)
      return true
    }
  }
  soldOut.add(1)
  return false
}

// From the Show page to a paid Booking. The Show page gives the device cookie a few seconds before the join at `at`, as
// a person is on the page before pressing join.
function buy(buyer, when, pays, at = 0) {
  const cookie = device(buyer)
  sleep(Math.max(0, at - Date.now()) / 1000)
  if (!join(buyer, cookie)) return
  const pass = waitForPass(buyer, cookie, when)
  if (pass === null) return
  pick(buyer)
  if (reserve(buyer, cookie, pass) && pays) pay(buyer, SHOW)
}

export function countdownBuyer() {
  const turn = exec.scenario.iterationInTest
  // Spread over the countdown, most in its last BURST_S seconds.
  const burst = OPEN_AT - BURST_S * 1000
  const now = Date.now()
  const at =
    Math.random() < 0.3
      ? now + Math.random() * Math.max(0, burst - now)
      : burst + Math.random() * (BURST_S - 1) * 1000
  sleep(Math.max(0, at - Date.now() - 5000) / 1000)
  buy(1 + turn, 'countdown', turn % NO_PAY_EVERY !== 0, at)
}

export function laterBuyer() {
  const turn = exec.scenario.iterationInTest
  // The even rate starts one iteration more than AFTER (one at each end; the trial run let in 201 of 200).
  if (turn >= AFTER) return
  buy(LATER_FROM + turn, 'open', turn % NO_PAY_EVERY !== 0)
}

// The seat map open from the countdown to the end. A Seat's end time is the store's clock plus the Reservation's 5
// minutes (the store is on this host), so the delay of a change is: now, less that time. A Seat that comes back after
// its end time ran out, and was not released (as rush.js's watchers).
export function watcher() {
  const buyer = WATCHERS_FROM + exec.scenario.iterationInTest
  const path = `/shows/${SHOW}/seat-map`
  const read = () => http.request(...bodiless(call(buyer, 'GET', 'seat-map', path, [200])))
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
