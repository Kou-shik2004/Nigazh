// The mixed run: Buyers arriving at RATE a second, 50 reservations a second (A3), searches, and
// light browsing of other Shows. `ONLY=search` runs the search load alone, to compare.
import crypto from 'k6/crypto'
import exec from 'k6/execution'

import { BUYERS, WORDS, oneOf, showId } from './lib/client.js'
import { arrive, otherShow, request, thresholds, warmedUp } from './lib/journey.js'

const RATE = Number(__ENV.RATE || 83)
const RESERVES = Number(__ENV.RESERVES || 50)
const SEARCHES = Number(__ENV.SEARCHES || 20)
const alone = __ENV.ONLY === 'search'

// The seeded Blocks of the sale Show: `md5(name)::uuid`, as seed.sql makes them.
const blocks = [0, 1, 2, 3, 4].map((position) => {
  const hex = crypto.md5(`loadtest-block-1-${position}`, 'hex')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
})

const search = { search: [500, 1000] }
const rest = {
  show: [300, 1000],
  'seat-map': [300, 1000],
  unknown: [300, 1000],
  reserve: [500, 1500],
  release: [500, 1500],
  browse: [300, 1000],
  'other-show': [300, 1000],
}

export const options = {
  discardResponseBodies: true,
  summaryTrendStats: ['med', 'p(95)', 'p(99)', 'max'],
  scenarios: Object.assign(
    warmedUp('search', SEARCHES, 'searcher'),
    alone ? {} : warmedUp('reads', RATE, 'buyer'),
    alone ? {} : warmedUp('writes', RESERVES, 'reserver'),
    alone ? {} : warmedUp('others', 10, 'other'),
  ),
  thresholds: thresholds(alone ? search : Object.assign({}, search, rest)),
}

export function buyer() {
  arrive()
}

// Reserve 2 Seats side by side, then let them go, so the Show never fills. Buyers are taken in
// turn: a release counts as unpaid, and 3 of those block an account (3.8).
export function reserver() {
  const account = (exec.scenario.iterationInTest % BUYERS) + 1
  const path = `/shows/${showId(1)}/reservation`
  const body = JSON.stringify({ blockId: blocks[oneOf(5) - 1], count: 2 })
  const held = request(account, 'PUT', 'reserve', path, [200, 409], body)
  if (held.status === 200) request(account, 'DELETE', 'release', path, [204])
}

export function searcher() {
  request(oneOf(BUYERS), 'GET', 'search', `/shows?text=${WORDS[oneOf(WORDS.length) - 1]}`, [200])
}

export function other() {
  const account = oneOf(BUYERS)
  if (Math.random() < 0.5) request(account, 'GET', 'browse', `/shows?page=${oneOf(5)}`, [200])
  else request(account, 'GET', 'other-show', `/shows/${otherShow()}`, [200])
}
