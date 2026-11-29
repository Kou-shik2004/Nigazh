// The load test's own sign-in (ADR 0014): an HS256 token for a seeded Buyer, held to the same
// claims as Clerk's. `LOAD_TEST_KEY` and `ISSUER` come from staging's `.env` (run.sh).
import crypto from 'k6/crypto'
import encoding from 'k6/encoding'

const key = __ENV.LOAD_TEST_KEY
const issuer = __ENV.ISSUER
// Staging's authorized party: the origin the site is opened on.
const origin = __ENV.ORIGIN || 'http://localhost:8080'
const header = encoding.b64encode(JSON.stringify({ alg: 'HS256', typ: 'JWT' }), 'rawurl')

export function token(buyer) {
  const now = Math.floor(Date.now() / 1000)
  const claims = { sub: `loadtest_${buyer}`, iss: issuer, azp: origin, iat: now, exp: now + 300 }
  const signed = `${header}.${encoding.b64encode(JSON.stringify(claims), 'rawurl')}`
  return `${signed}.${crypto.hmac('sha256', key, signed, 'base64rawurl')}`
}
