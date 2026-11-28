import { createFileRoute } from '@tanstack/react-router'

import { ApiError } from '@/lib/errors'
import { meOptions } from '@/lib/me'
import { strings } from '@/strings'

// The Organizer area (frontend design 2): only an Organizer sees it. Anyone else gets the same "no access" page as a 403
// from the API, which checks every call as well (3.23). A crash inside it is caught by the router's default error
// component, inside the page, with the header still there (frontend design 7, E8).
export const Route = createFileRoute('/_authed/_organizer')({
  beforeLoad: async ({ context }) => {
    const me = await context.queryClient.ensureQueryData(meOptions())
    if (me.role !== 'organizer') {
      throw new ApiError({
        status: 403,
        code: 'FORBIDDEN',
        message: strings.errorTexts.FORBIDDEN,
        errors: [],
        override: false,
        action: null,
        requestId: null,
        retryAfter: null,
      })
    }
  },
})
