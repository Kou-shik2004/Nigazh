import { createFileRoute, redirect } from '@tanstack/react-router'

import { meOptions } from '@/lib/me'

// Organizer functions need an approved profile (3.22); a pending or rejected one is sent to the page that says so.
export const Route = createFileRoute('/_authed/_organizer/_approved')({
  beforeLoad: async ({ context }) => {
    const me = await context.queryClient.ensureQueryData(meOptions())
    if (me.organizerProfileStatus !== 'approved') {
      throw redirect({ to: '/organizer/apply' })
    }
  },
})
