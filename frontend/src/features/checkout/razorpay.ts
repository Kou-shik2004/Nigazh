// Razorpay's Checkout script (frontend design 7), loaded once, on the first press of Pay. The types are only what this
// app uses of it (Razorpay's Standard Checkout documentation).
const SCRIPT = 'https://checkout.razorpay.com/v1/checkout.js'

type CheckoutResponse = {
  razorpay_order_id: string
  razorpay_payment_id: string
  razorpay_signature: string
}

type CheckoutOptions = {
  key: string
  order_id: string
  // In paise.
  amount: number
  currency: 'INR'
  name: string
  // In seconds: Checkout closes when the Reservation ends.
  timeout: number
  handler: (response: CheckoutResponse) => void
  modal: { ondismiss: () => void }
  // Fills Checkout's mobile number screen, which comes before any payment method.
  prefill?: { contact: string }
}

// Test mode only (a `rzp_test_` key: the demo, where no money moves). The app collects no phone number, and Checkout
// asks for one first; Razorpay's own example number skips that screen, so a visitor never types personal details
// (Razorpay Standard Checkout, prefill.contact, format +<country code><number>; tried 2 Dec 2026).
const TEST_CONTACT = '+919000090000'

export function testModePrefill(keyId: string): Pick<CheckoutOptions, 'prefill'> {
  return keyId.startsWith('rzp_test_') ? { prefill: { contact: TEST_CONTACT } } : {}
}

export type Checkout = {
  open: () => void
  // Not in the documentation read, so called only when it is there.
  close?: () => void
  on: (
    event: 'payment.failed',
    listener: (response: { error: { description: string } }) => void,
  ) => void
}

type CheckoutConstructor = new (options: CheckoutOptions) => Checkout

declare global {
  interface Window {
    Razorpay?: CheckoutConstructor
  }
}

let loading: Promise<CheckoutConstructor> | null = null

export function loadRazorpay(): Promise<CheckoutConstructor> {
  loading ??= new Promise((resolve, reject) => {
    const script = document.createElement('script')
    const failed = () => {
      // The next press tries again.
      loading = null
      script.remove()
      reject(new Error('Razorpay Checkout did not load'))
    }
    script.src = SCRIPT
    script.addEventListener('load', () => {
      if (window.Razorpay) resolve(window.Razorpay)
      else failed()
    })
    script.addEventListener('error', failed)
    document.head.append(script)
  })
  return loading
}

// The API's decimal string in paise, worked out from its digits: no step through a binary fraction.
export function toPaise(amount: string): number {
  const [rupees = '0', paise = ''] = amount.split('.')
  return Number(rupees + paise.padEnd(2, '0').slice(0, 2))
}
