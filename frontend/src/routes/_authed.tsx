import { createFileRoute, redirect } from '@tanstack/react-router'

import { Spinner } from '@/components/ui/spinner'
import { meOptions } from '@/lib/me'
import { strings } from '@/strings'

// The guard of every page that needs sign-in (frontend design 2, A1). A signed-out person is sent to sign-in with the page
// they wanted in the address; a signed-in one has their account read into the cache before the page shows, so no page
// renders for the wrong person. The API checks every call as well (3.23): this is the page's convenience, not the lock.
export const Route = createFileRoute('/_authed')({
  beforeLoad: async ({ context, location }) => {
    // Waits for Clerk's answer when the page is opened before Clerk has loaded.
    if (!(await context.auth.signedIn)) {
      throw redirect({
        to: '/sign-in/$',
        params: { _splat: '' },
        search: { redirect_url: location.href },
      })
    }
    await context.queryClient.ensureQueryData(meOptions())
  },
  // While the guard waits for Clerk's answer and the account (after the router's 200 ms, frontend design 4).
  pendingComponent: () => (
    <output aria-label={strings.loading} className="flex justify-center py-3xl">
      <Spinner className="size-8" />
    </output>
  ),
})
