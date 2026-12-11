import { SignUp } from '@clerk/react'
import { createFileRoute } from '@tanstack/react-router'

import { AcceptNotices } from '@/components/accept-notices'
import { AccountKind } from '@/components/account-kind'
import { Landing } from '@/components/landing'
import { pageHead } from '@/lib/page-head'
import { strings } from '@/strings'

// Public (frontend design 2): the same Clerk sign-up, then on to the apply page, which makes the account an Organizer's
// (3.22). Someone who has an account signs in and lands there too.
export const Route = createFileRoute('/organizer/sign-up/$')({
  head: () => pageHead(strings.pages.organizerSignUp),
  component: OrganizerSignUpPage,
})

function OrganizerSignUpPage() {
  return (
    <Landing title={strings.landing.organizerTitle} intro={strings.organizerSignUp.intro}>
      <AccountKind />
      <SignUp
        routing="path"
        path="/organizer/sign-up"
        signInUrl="/sign-in?redirect_url=%2Forganizer%2Fapply"
        forceRedirectUrl="/organizer/apply"
      />
      <AcceptNotices />
    </Landing>
  )
}
