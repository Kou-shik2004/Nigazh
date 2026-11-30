import { SignUp } from '@clerk/react'
import { createFileRoute, Link } from '@tanstack/react-router'

import { AcceptNotices } from '@/components/accept-notices'
import { Landing } from '@/components/landing'
import { pageHead } from '@/lib/page-head'
import { strings } from '@/strings'

// Public (frontend design 2): a new Buyer. The splat takes the steps Clerk adds below `/sign-up` (the emailed code).
export const Route = createFileRoute('/sign-up/$')({
  head: () => pageHead(strings.pages.signUp),
  component: SignUpPage,
})

function SignUpPage() {
  return (
    <Landing title={strings.landing.title} intro={strings.site.description}>
      <SignUp routing="path" path="/sign-up" signInUrl="/sign-in" forceRedirectUrl="/shows" />
      <p className="type-body-sm text-muted-foreground">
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
