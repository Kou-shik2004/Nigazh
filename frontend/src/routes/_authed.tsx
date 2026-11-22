import { createFileRoute, redirect } from '@tanstack/react-router'

import { meOptions } from '@/lib/me'

// The guard of every page that needs sign-in (frontend design 2, A1). A signed-out person is sent to sign-in with the page
// they wanted in the address; a signed-in one has their account read into the cache before the page shows, so no page
// renders for the wrong person. The API checks every call as well (3.23): this is the page's convenience, not the lock.
export const Route = createFileRoute('/_authed')({
  beforeLoad: async ({ context, location }) => {
    if (!context.auth.isSignedIn) {
      throw redirect({
        to: '/sign-in/$',
        params: { _splat: '' },
        search: { redirect: location.href },
      })
    }
    await context.queryClient.ensureQueryData(meOptions())
  },
})
