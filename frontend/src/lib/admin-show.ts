import { queryOptions } from '@tanstack/react-query'

import { adminShowsReadAnyShowQueryKey } from '@/client/@tanstack/react-query.gen'
import { adminShowsReadAnyShow } from '@/client/sdk.gen'

// The Show as the Admin reads it, with its `ETag`, which a change sends back as `If-Match` (low-level 2). Its key is the
// generated one with a mark, so whatever invalidates the Show invalidates this too.
export function adminShowOptions(showId: string) {
  const [key] = adminShowsReadAnyShowQueryKey({ path: { showId } })
  return queryOptions({
    queryKey: [{ ...key, withEtag: true }],
    queryFn: async ({ signal }) => {
      const { data, response } = await adminShowsReadAnyShow({
        path: { showId },
        signal,
        throwOnError: true,
      })
      return { show: data, etag: response.headers.get('ETag') ?? '' }
    },
    staleTime: 30_000,
  })
}
