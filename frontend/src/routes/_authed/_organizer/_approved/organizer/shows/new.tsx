import { createFileRoute } from '@tanstack/react-router'

import { pageHead } from '@/lib/page-head'
import { strings } from '@/strings'

// Only the title for now: the Show form is 14-07.
export const Route = createFileRoute('/_authed/_organizer/_approved/organizer/shows/new')({
  head: () => pageHead(strings.pages.newShow),
  component: () => <h1 className="type-display-sm">{strings.pages.newShow}</h1>,
})
