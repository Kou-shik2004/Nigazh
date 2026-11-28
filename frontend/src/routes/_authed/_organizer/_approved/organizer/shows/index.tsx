import { createFileRoute } from '@tanstack/react-router'

import { pageHead } from '@/lib/page-head'
import { strings } from '@/strings'

// The Organizer's own Shows. The table is 14-06's.
export const Route = createFileRoute('/_authed/_organizer/_approved/organizer/shows/')({
  head: () => pageHead(strings.pages.organizerShows),
  component: OrganizerShows,
})

function OrganizerShows() {
  return (
    <section aria-labelledby="organizer-shows-heading">
      <h1 id="organizer-shows-heading" className="type-display-sm">
        {strings.pages.organizerShows}
      </h1>
    </section>
  )
}
