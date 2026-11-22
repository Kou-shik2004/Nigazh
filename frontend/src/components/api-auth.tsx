import { useClerk } from '@clerk/react'
import { useEffect } from 'react'

import { connectClerk } from '@/lib/api'

// Hands the real Clerk to the API client (frontend design 3, E3) and takes it back when it is removed. Renders nothing.
// An effect, because this is a subscription to a system outside React.
export function ApiAuth() {
  const clerk = useClerk()
  useEffect(
    () =>
      connectClerk({
        // Read at each call: the session changes when a person signs in or out.
        getToken: (options) => clerk.session?.getToken(options) ?? Promise.resolve(null),
        signOut: (redirectUrl) => clerk.signOut({ redirectUrl }),
        addListener: (callback) => clerk.addListener(callback),
      }),
    [clerk],
  )
  return null
}
