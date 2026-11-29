// What every script sends with a request, and the seeded data's names (seed.sql).
import crypto from 'k6/crypto'

import { token } from './auth.js'

export const BASE = __ENV.BASE_URL || 'http://127.0.0.1:8080'
export const BUYERS = 50000
export const SHOWS = 1000
export const WORDS = ['Monsoon', 'Harbour', 'Neon', 'Copper', 'Paper', 'Lanterns', 'Ragas', 'Coast']

export const oneOf = (count) => 1 + Math.floor(Math.random() * count)

// The same ID as Postgres's `md5(name)::uuid`.
function uuidOf(name) {
  const hex = crypto.md5(name, 'hex')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}

export const showId = (n) => uuidOf(`loadtest-show-${n}`)
// An ID no Show has: the share of requests for things that do not exist (standard 14).
export const unknownId = () => uuidOf(`loadtest-nothing-${oneOf(100000)}`)

// One Buyer's request. The address stands for the Buyer's own network, which CloudFront would
// name: without it every request is one client to the per-IP limits. It follows the Buyer and not
// the virtual user, because a request with no device cookie has a small budget per address (3.9).
export function params(buyer, route, extra = {}) {
  const address = `10.${(buyer >> 16) & 255}.${(buyer >> 8) & 255}.${buyer & 255}:40000`
  return {
    headers: { Authorization: `Bearer ${token(buyer)}`, 'CloudFront-Viewer-Address': address },
    tags: { route, name: route },
    ...extra,
  }
}
