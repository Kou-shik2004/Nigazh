import { SignIn } from '@clerk/react'
import { createFileRoute } from '@tanstack/react-router'
import { z } from 'zod'

import { pageHead } from '@/lib/page-head'
import { safeReturnPath } from '@/lib/return-path'
import { strings } from '@/strings'

// Public (frontend design 2). The splat takes the steps Clerk adds below `/sign-in` (a code, a second factor).
export const Route = createFileRoute('/sign-in/$')({
  // The page a person wanted, written by the guard. Anyone can write it, so it is checked where it is used.
  validateSearch: z.object({ redirect: z.string().optional().catch(undefined) }),
  head: () => pageHead(strings.pages.signIn),
  component: SignInPage,
})

function SignInPage() {
  const { redirect } = Route.useSearch()
  return (
    <div className="flex justify-center">
      {/* `routing="path"`: in React Clerk's default is hash routing, which would keep its steps in the URL's `#`. */}
      <SignIn routing="path" path="/sign-in" forceRedirectUrl={safeReturnPath(redirect)} />
    </div>
  )
}
