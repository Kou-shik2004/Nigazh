import { createFileRoute } from '@tanstack/react-router'

import { Confirming, PaymentPage } from '@/features/payment/payment-page'
import { paymentOptions } from '@/features/payment/queries'
import { pageHead } from '@/lib/page-head'
import { strings } from '@/strings'

export const Route = createFileRoute('/_authed/payments/$paymentId')({
  loader: ({ context, params }) =>
    context.queryClient.ensureQueryData(paymentOptions(params.paymentId)),
  head: () => pageHead(strings.payment.title),
  pendingComponent: Confirming,
  component: Payment,
})

function Payment() {
  const { paymentId } = Route.useParams()
  return <PaymentPage key={paymentId} paymentId={paymentId} />
}
