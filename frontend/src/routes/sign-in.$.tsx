import { SignIn } from '@clerk/react'
import { createFileRoute } from '@tanstack/react-router'
import { z } from 'zod'

import { AcceptNotices } from '@/components/accept-notices'
import { DemoLogins } from '@/components/demo-logins'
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
  const { demoLogins } = Route.useRouteContext()
  return (
    <div className="flex flex-col items-center gap-xl">
      <p className="max-w-prose text-center type-body-md text-muted-foreground">
        {strings.site.description}
      </p>
      {/* `routing="path"`: in React Clerk's default is hash routing, which would keep its steps in the URL's `#`. */}
      <div className="flex flex-col items-center gap-xl lg:flex-row lg:items-start">
        <SignIn
          routing="path"
          path="/sign-in"
          signUpUrl="/sign-up"
          forceRedirectUrl={safeReturnPath(redirect)}
        />
        {demoLogins.length > 0 && <DemoLogins logins={demoLogins} />}
      </div>
      <AcceptNotices />
    </div>
  )
}
