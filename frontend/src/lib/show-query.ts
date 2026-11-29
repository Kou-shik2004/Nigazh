import { showsReadShowOptions } from '@/client/@tanstack/react-query.gen'

// One Show, kept a minute (frontend design 3, "How fresh each query must be"). The Show page, the seat map page and
// their loaders read it through these same options.
export function showOptions(showId: string) {
  return { ...showsReadShowOptions({ path: { showId } }), staleTime: 60_000 }
}
