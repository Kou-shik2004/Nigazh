import { createFileRoute } from '@tanstack/react-router'

import { pageHead } from '@/lib/page-head'
import { strings } from '@/strings'

// Only the title for now: the edit form is 14-08.
export const Route = createFileRoute('/_authed/_organizer/_approved/organizer/shows/$showId/edit')({
  head: () => pageHead(strings.pages.editShow),
  component: () => <h1 className="type-display-sm">{strings.pages.editShow}</h1>,
})
