import { useQuery, useQueryClient } from '@tanstack/react-query'

import { organizerSalesReadSalesOptions } from '@/client/@tanstack/react-query.gen'
import { zShowSales } from '@/client/zod.gen'
import { useEventStream } from '@/lib/use-event-stream'

const EVENTS = ['sales', 'resync'] as const

// The sales numbers, kept live (frontend design 6): the stream opens first and then reads, each `sales` message
// replaces the numbers, and the stream closes while the tab is hidden.
export function useSalesStream(showId: string) {
  const queryClient = useQueryClient()
  const options = { ...organizerSalesReadSalesOptions({ path: { showId } }), staleTime: 0 }
  // Not read by itself: `enabled` and not `skipToken`, so "Try again" has a query function.
  const sales = useQuery({ ...options, enabled: false })
  const read = () => void sales.refetch()
  const { live } = useEventStream({
    url: `/api/v1/organizer/shows/${showId}/sales/stream`,
    events: EVENTS,
    onOpen: read,
    onMessage: (event, data) => {
      if (event === 'resync') {
        read()
        return
      }
      // A read still on its way must not put older numbers over these.
      void queryClient.cancelQueries({ queryKey: options.queryKey })
      queryClient.setQueryData(options.queryKey, zShowSales.parse(JSON.parse(data)))
    },
    // The numbers are still shown when the stream cannot be opened, only not live.
    onUnreachable: read,
    closeWhenHidden: true,
  })
  return { sales, live, read }
}
