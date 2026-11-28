import { SignUp } from '@clerk/react'
import { createFileRoute } from '@tanstack/react-router'

import { AcceptNotices } from '@/components/accept-notices'
import { pageHead } from '@/lib/page-head'
import { strings } from '@/strings'

// Public (frontend design 2): a new Buyer. The splat takes the steps Clerk adds below `/sign-up` (the emailed code).
export const Route = createFileRoute('/sign-up/$')({
  head: () => pageHead(strings.pages.signUp),
  component: SignUpPage,
})

function SignUpPage() {
  return (
    <div className="flex flex-col items-center gap-xl">
      <p className="max-w-prose text-center type-body-md text-muted-foreground">
        {strings.site.description}
      </p>
      <SignUp routing="path" path="/sign-up" signInUrl="/sign-in" forceRedirectUrl="/shows" />
      <AcceptNotices />
    </div>
  )
}
