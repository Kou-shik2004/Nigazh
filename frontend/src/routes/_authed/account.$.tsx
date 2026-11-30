import { UserProfile } from '@clerk/react'
import { createFileRoute } from '@tanstack/react-router'

import { pageHead } from '@/lib/page-head'
import { strings } from '@/strings'

// Clerk's own account page (3.22): email, password, Google, and Delete account. The splat takes its sub-pages.
export const Route = createFileRoute('/_authed/account/$')({
  head: () => pageHead(strings.pages.account),
  component: AccountPage,
})

function AccountPage() {
  return (
    <section aria-labelledby="account-heading" className="flex flex-col items-center gap-xl">
      <h1 id="account-heading" className="self-start type-headline-lg">
        {strings.pages.account}
      </h1>
      <UserProfile routing="path" path="/account" />
    </section>
  )
}
