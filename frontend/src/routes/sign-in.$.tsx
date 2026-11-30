import { SignIn } from '@clerk/react'
import { createFileRoute, Link } from '@tanstack/react-router'
import { z } from 'zod'

import { AcceptNotices } from '@/components/accept-notices'
import { Landing } from '@/components/landing'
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
    <Landing title={strings.landing.title} intro={strings.site.description}>
      {/* `routing="path"`: in React Clerk's default is hash routing, which would keep its steps in the URL's `#`. */}
      <SignIn
        routing="path"
        path="/sign-in"
        signUpUrl="/sign-up"
        forceRedirectUrl={safeReturnPath(redirect)}
      />
      <p className="text-center type-body-sm text-muted-foreground">
        {strings.organizerSignUp.ask}{' '}
        <Link
          to="/organizer/sign-up/$"
          params={{ _splat: '' }}
          className="text-primary underline underline-offset-4"
        >
          {strings.organizerSignUp.link}
        </Link>
      </p>
      <AcceptNotices />
    </Landing>
  )
}
