import { SignIn } from '@clerk/react'
import { createFileRoute, Link } from '@tanstack/react-router'
import { z } from 'zod'

import { pageHead } from '@/lib/page-head'
import { safeReturnPath } from '@/lib/return-path'
import { strings } from '@/strings'

const noticeClass = 'text-primary underline underline-offset-4'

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
    <div className="flex flex-col items-center gap-xl">
      <p className="max-w-prose text-center type-body-md text-muted-foreground">
        {strings.site.description}
      </p>
      {/* `routing="path"`: in React Clerk's default is hash routing, which would keep its steps in the URL's `#`. */}
      <SignIn routing="path" path="/sign-in" forceRedirectUrl={safeReturnPath(redirect)} />
      {/* The notices are also in the footer; here they sit where the person is about to accept them (E11). */}
      <p className="type-body-sm text-muted-foreground">
        {strings.signInNotices.before}{' '}
        <Link to="/terms" className={noticeClass}>
          {strings.pages.terms}
        </Link>{' '}
        {strings.signInNotices.between}{' '}
        <Link to="/privacy" className={noticeClass}>
          {strings.pages.privacy}
        </Link>
        .
      </p>
    </div>
  )
}
