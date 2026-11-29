import { queryOptions } from '@tanstack/react-query'

import { paymentsReadPaymentQueryKey } from '@/client/@tanstack/react-query.gen'
import { paymentsReadPayment } from '@/client/sdk.gen'

// One payment, read until it is final (frontend design 3): as often as the answer's `Retry-After` says.
export function paymentOptions(paymentId: string) {
  const path = { paymentId }
  return queryOptions({
    queryKey: paymentsReadPaymentQueryKey({ path }),
    queryFn: async ({ signal }) => {
      const { data, response } = await paymentsReadPayment({ path, signal, throwOnError: true })
      return { ...data, retryAfter: Number(response.headers.get('Retry-After') ?? 2) }
    },
    staleTime: 0,
    refetchInterval: ({ state }) =>
      state.data && state.data.status !== 'created' ? false : (state.data?.retryAfter ?? 2) * 1000,
  })
}
