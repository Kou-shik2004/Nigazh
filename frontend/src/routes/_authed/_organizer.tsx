import { createFileRoute } from '@tanstack/react-router'

import { forbidden } from '@/lib/errors'
import { meOptions } from '@/lib/me'

// The Organizer area (frontend design 2): only an Organizer sees it. Anyone else gets the same "no access" page as a 403
// from the API, which checks every call as well (3.23). A crash inside it is caught by the router's default error
// component, inside the page, with the header still there (frontend design 7, E8).
export const Route = createFileRoute('/_authed/_organizer')({
  beforeLoad: async ({ context }) => {
    const me = await context.queryClient.ensureQueryData(meOptions())
    if (me.role !== 'organizer') {
      throw forbidden()
    }
  },
})
