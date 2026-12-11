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
  // The page a person wanted, written by the guard. Anyone can write it, so it is checked where it is used. Clerk's own
  // name: Clerk carries `redirect_url` to its later steps (`/sign-in/factor-one`) and drops any other parameter.
  validateSearch: z.object({ redirect_url: z.string().optional().catch(undefined) }),
  head: () => pageHead(strings.pages.signIn),
  component: SignInPage,
})

function SignInPage() {
  const { redirect_url: wanted } = Route.useSearch()
  return (
    <Landing title={strings.landing.title} intro={strings.site.description}>
      {/* `routing="path"`: in React Clerk's default is hash routing, which would keep its steps in the URL's `#`.
          `transferable={false}`: sign-in only signs in to an account that exists. Clerk otherwise makes a new account for
          a Google email it does not know (an "opaque sign-up"); making an account is sign-up's job (Koushik, 4 Dec). */}
      <SignIn
        routing="path"
        transferable={false}
        path="/sign-in"
        signUpUrl="/sign-up"
        forceRedirectUrl={safeReturnPath(wanted)}
        // Clerk mounts its card once its own code has loaded; until then this box holds the card's place, so the link
        // and the notices below do not drop (CLS 0.126 on Lighthouse desktop, V1.1 22). The card is 496 px tall and at
        // most 400 px wide (measured on production, 10 Dec, at 1350 and 390 px).
        fallback={
          <div
            aria-hidden="true"
            className="h-124 w-full max-w-100 rounded-lg border border-border bg-surface"
          />
        }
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
