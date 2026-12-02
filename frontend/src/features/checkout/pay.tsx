import { useMutation } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import isNetworkError from 'is-network-error'
import { useEffect, useRef, useState } from 'react'

import {
  paymentsStartPaymentMutation,
  paymentsTakeCheckoutResultMutation,
} from '@/client/@tanstack/react-query.gen'
import type { PaymentStarted } from '@/client/types.gen'
import { FormError } from '@/components/form-error'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'
import { ApiError, type ErrorCode, errorText } from '@/lib/errors'
import { strings } from '@/strings'

import { type Checkout, loadRazorpay, testModePrefill, toPaise } from './razorpay'

const handledCodes: ErrorCode[] = ['PAYMENTS_UNAVAILABLE', 'SHOW_CANCELLED', 'REQUEST_IN_PROGRESS']

// A refusal this page says in place.
const isRefusal = (error: unknown) =>
  error instanceof ApiError && handledCodes.some((code) => code === error.code)

// A request that got no answer is sent twice more.
const retryUnanswered = (failures: number, error: unknown) => failures < 2 && isNetworkError(error)

// Not final answers: the same press's key is sent again after these.
const unfinished = ['REQUEST_IN_PROGRESS', 'RATE_LIMITED']

// "Pay" (frontend design 7, "Razorpay Checkout in the page"). `onSent` tells the page that Checkout succeeded, so the
// timer's end and the leave question no longer apply.
export function Pay({ showId, onSent }: { showId: string; onSent: () => void }) {
  const navigate = useNavigate()
  // One key per press, kept while a request has had no final answer, so a resend never makes a second payment.
  const key = useRef<string | null>(null)
  // Checkout is loading or open.
  const [open, setOpen] = useState(false)
  // Razorpay's reason for a failed try, or that Checkout did not load.
  const [failure, setFailure] = useState<string | null>(null)

  // Checkout never opens, or stays open, over another page: the Seats may be released by then.
  const page = useRef<{ left: boolean; checkout: Checkout | null }>({ left: false, checkout: null })
  useEffect(() => {
    const current = page.current
    current.left = false
    return () => {
      current.left = true
      current.checkout?.close?.()
    }
  }, [])
  const result = useMutation({
    ...paymentsTakeCheckoutResultMutation(),
    retry: retryUnanswered,
    // On to the confirming page whatever the answer: the money may be taken, and the server also learns of it from
    // Razorpay's webhook.
    // `replace`: Back must not return to a checkout of Seats already paid for.
    onSettled: (_data, _error, { path }) =>
      navigate({ to: '/payments/$paymentId', params: path, replace: true, ignoreBlocker: true }),
  })

  const openCheckout = async ({
    paymentId,
    orderId,
    keyId,
    total,
    timeoutSeconds,
  }: PaymentStarted) => {
    try {
      const Razorpay = await loadRazorpay()
      if (page.current.left) return
      const checkout = new Razorpay({
        key: keyId,
        order_id: orderId,
        amount: toPaise(total),
        currency: 'INR',
        name: strings.appName,
        timeout: timeoutSeconds,
        handler: (response) => {
          onSent()
          result.mutate({
            path: { paymentId },
            body: {
              razorpayOrderId: response.razorpay_order_id,
              razorpayPaymentId: response.razorpay_payment_id,
              razorpaySignature: response.razorpay_signature,
            },
          })
        },
        modal: { ondismiss: () => setOpen(false) },
        ...testModePrefill(keyId),
      })
      checkout.on('payment.failed', ({ error }) => setFailure(error.description))
      page.current.checkout = checkout
      checkout.open()
    } catch {
      setOpen(false)
      setFailure(strings.errorTexts.PAYMENTS_UNAVAILABLE)
    }
  }

  const start = useMutation({
    ...paymentsStartPaymentMutation(),
    meta: { handledCodes },
    retry: retryUnanswered,
    onSuccess: (payment) => {
      key.current = null
      if (page.current.left) return undefined
      return openCheckout(payment)
    },
    onError: (error) => {
      setOpen(false)
      // A refusal is a final answer; a failure of ours or of the network is not.
      if (error instanceof ApiError && error.status < 500 && !unfinished.includes(error.code)) {
        key.current = null
      }
    },
  })
  const pending = open || start.isPending || result.isPending || result.isSuccess
  const refused = isRefusal(start.error)
  const press = () => {
    if (pending) return
    setOpen(true)
    setFailure(null)
    key.current ??= crypto.randomUUID()
    start.mutate({ headers: { 'Idempotency-Key': key.current }, body: { showId } })
  }

  return (
    <div className="flex flex-col items-stretch gap-sm">
      <Button
        size="lg"
        disabled={pending}
        focusableWhenDisabled
        aria-busy={pending}
        onClick={press}
      >
        {pending && <Spinner />}
        {strings.checkout.pay}
      </Button>
      <FormError message={failure ?? (refused ? errorText(start.error) : undefined)} />
    </div>
  )
}
