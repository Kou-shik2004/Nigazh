// The correctness run (standard 14, CIN4): in Block 1 of Show 12, PAIRS pairs of Seats, each asked for
// by 10 Buyers at once, while Buyers read the sale Show. One of the 10 wins and pays, sending
// Checkout's result twice at once. The thresholds are the exact result. Run with FAKE_RAZORPAY=1, after
// reset.sh; verify.sh after it.
import http from 'k6/http'
import exec from 'k6/execution'
import { Counter } from 'k6/metrics'

import { call, judge, pay } from './lib/book.js'
import { showId } from './lib/client.js'
import { arrive, warmedUp } from './lib/journey.js'

const SHOW = showId(12)
const PAIRS = Number(__ENV.PAIRS || 500)
const PAIR_RATE = Number(__ENV.PAIR_RATE || 1)
const RIVALS = 10
const READS = Number(__ENV.READS || 83)
const SECONDS = Math.ceil(PAIRS / PAIR_RATE) + 2

const won = new Counter('reserve_won')
const lost = new Counter('reserve_lost')
const other = new Counter('reserve_other')

export const options = {
  // All 10 rivals are sent together: k6 sends 6 at a time to one host unless told otherwise.
  batch: RIVALS,
  batchPerHost: RIVALS,
  summaryTrendStats: ['med', 'p(95)', 'p(99)', 'max'],
  scenarios: Object.assign(warmedUp('reads', READS, 'reader'), {
    race: {
      executor: 'constant-arrival-rate',
      exec: 'racers',
      rate: PAIR_RATE,
      timeUnit: '1s',
      duration: `${SECONDS}s`,
      startTime: '30s',
      preAllocatedVUs: 60 * PAIR_RATE,
      gracefulStop: '60s',
    },
  }),
  thresholds: {
    dropped_iterations: ['count==0'],
    reserve_won: [`count==${PAIRS}`],
    reserve_lost: [`count==${PAIRS * (RIVALS - 1)}`],
    reserve_other: ['count==0'],
    paid: [`count==${PAIRS}`],
    server_errors: ['count==0'],
  },
}
// The reads run for as long as the race does.
options.scenarios.reads.duration = `${SECONDS}s`

export function reader() {
  arrive()
}

export function racers() {
  const pair = exec.scenario.iterationInTest
  if (pair >= PAIRS) return
  // Seat indexes of Block 1 run along its rows of 50 from 0, so a pair is two Seats side by side.
  const body = JSON.stringify({ seats: [2 * pair, 2 * pair + 1] })
  const accounts = Array.from({ length: RIVALS }, (_, rival) => 1 + pair * RIVALS + rival)
  const answers = http.batch(
    accounts.map((account) =>
      call(account, 'PUT', 'reserve', `/shows/${SHOW}/reservation`, [200, 409], body),
    ),
  )
  const winners = []
  answers.forEach((answer, rival) => {
    if (answer.status === 200) {
      won.add(1)
      winners.push(accounts[rival])
    } else if (answer.status === 409 && answer.json('code') === 'SEAT_TAKEN') {
      lost.add(1)
    } else {
      other.add(1)
      judge(answer, 'reserve', [])
    }
  })
  for (const winner of winners) pay(winner, SHOW, { twice: true })
}
