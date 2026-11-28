import { SignUp } from '@clerk/react'
import { createFileRoute } from '@tanstack/react-router'

import { AcceptNotices } from '@/components/accept-notices'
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
    <div className="flex flex-col items-center gap-xl">
      <p className="max-w-prose text-center type-body-md text-muted-foreground">
        {strings.organizerSignUp.intro}
      </p>
      <SignUp
        routing="path"
        path="/organizer/sign-up"
        signInUrl="/sign-in?redirect=%2Forganizer%2Fapply"
        forceRedirectUrl="/organizer/apply"
      />
      <AcceptNotices />
    </div>
  )
}
