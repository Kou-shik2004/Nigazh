// One Buyer buying Seats: reserve, start the payment, hand back Checkout's signed result, and read the
// payment until it is final. Razorpay is the stand-in (fake-razorpay.py), so the result is signed here
// as Checkout signs it: HMAC of `order|payment` with the key secret.
import crypto from 'k6/crypto'
import { sleep } from 'k6'
import http from 'k6/http'
import { Counter, Trend } from 'k6/metrics'

import { BASE, params } from './client.js'

export const paid = new Counter('paid')
export const notPaid = new Counter('not_paid')
export const refused = new Counter('refused')
export const serverErrors = new Counter('server_errors')
export const timeToPaid = new Trend('time_to_paid', true)

// The app asks for a read every 2 s. 45 s keeps one Buyer under the 30 requests a minute an address
// without a device cookie may send (3.9).
const POLL_SECONDS = 2
const WAIT_SECONDS = Number(__ENV.WAIT_SECONDS || 45)

export function blockId(show, position) {
  const hex = crypto.md5(`loadtest-block-${show}-${position}`, 'hex')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}

export function call(buyer, method, route, path, statuses, body = null, headers = {}) {
  const options = params(buyer, route, {
    responseCallback: http.expectedStatuses(...statuses),
    responseType: 'text',
    timeout: '30s',
  })
  Object.assign(options.headers, headers)
  if (body !== null) options.headers['Content-Type'] = 'application/json'
  return [method, `${BASE}/api/v1${path}`, body, options]
}

// Counts an answer that is not the one wanted, by its error code.
export function judge(response, route, wanted) {
  if (wanted.includes(response.status)) return true
  let code = 'none'
  try {
    code = response.json('code')
  } catch {
    // No JSON body: a timeout or the proxy's own page.
  }
  refused.add(1, { route, code: String(code), status: String(response.status) })
  // The global cap's 503 is a documented refusal; any other 5xx, and no answer, is an error.
  if (response.status === 0 || (response.status >= 500 && code !== 'SERVICE_BUSY')) serverErrors.add(1)
  console.warn(`${route} answered ${response.status} ${code}`)
  return false
}

const uuid = () => {
  const hex = crypto.md5(`${Math.random()}-${Date.now()}-${__VU}-${__ITER}`, 'hex')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}

// From a held Reservation to a Booking. `twice` sends Checkout's result twice at once: two settle
// tasks for one payment (low-level 8, Race tests).
export function pay(buyer, show, { twice = false } = {}) {
  const started = http.request(
    ...call(buyer, 'POST', 'start-payment', '/payments', [201], JSON.stringify({ showId: show }), {
      'Idempotency-Key': uuid(),
    }),
  )
  if (!judge(started, 'start-payment', [201])) return
  const payment = started.json()
  const gatewayPayment = `pay_${payment.orderId.slice('order_'.length)}`
  const result = JSON.stringify({
    razorpayOrderId: payment.orderId,
    razorpayPaymentId: gatewayPayment,
    razorpaySignature: crypto.hmac(
      'sha256',
      __ENV.RAZORPAY_KEY_SECRET,
      `${payment.orderId}|${gatewayPayment}`,
      'hex',
    ),
  })
  const handBack = call(
    buyer,
    'PUT',
    'checkout-result',
    `/payments/${payment.paymentId}/checkout-result`,
    [202],
    result,
  )
  const sentAt = Date.now()
  const answers = twice ? http.batch([handBack, handBack]) : [http.request(...handBack)]
  if (!answers.map((answer) => judge(answer, 'checkout-result', [202])).some(Boolean)) return

  while (Date.now() - sentAt < WAIT_SECONDS * 1000) {
    sleep(POLL_SECONDS)
    const read = http.request(
      ...call(buyer, 'GET', 'read-payment', `/payments/${payment.paymentId}`, [200]),
    )
    if (!judge(read, 'read-payment', [200])) return
    const status = read.json('status')
    if (status === 'paid') {
      paid.add(1)
      timeToPaid.add(Date.now() - sentAt)
      return
    }
    if (status === 'failed') {
      notPaid.add(1, { reason: String(read.json('failureReason')) })
      return
    }
  }
  notPaid.add(1, { reason: 'still_waiting' })
}
