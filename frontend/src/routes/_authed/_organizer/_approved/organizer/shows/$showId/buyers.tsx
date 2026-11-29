import { createFileRoute } from '@tanstack/react-router'

import { pageHead } from '@/lib/page-head'
import { strings } from '@/strings'

// Only the title for now: the Buyer list is 14-10.
export const Route = createFileRoute(
  '/_authed/_organizer/_approved/organizer/shows/$showId/buyers',
)({
  head: () => pageHead(strings.pages.buyers),
  component: () => <h1 className="type-display-sm">{strings.pages.buyers}</h1>,
})
