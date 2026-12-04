import { UserProfile } from '@clerk/react'
import { createFileRoute } from '@tanstack/react-router'

import { DeleteAccount } from '@/features/account/delete-account'
import { pageHead } from '@/lib/page-head'
import { strings } from '@/strings'

// Clerk's own account page (3.22): email, password and Google; the splat takes its sub-pages. Deleting the account is our
// own section under it (V1.1 03): Clerk's Delete button is switched off at Clerk.
export const Route = createFileRoute('/_authed/account/$')({
  head: () => pageHead(strings.pages.account),
  component: AccountPage,
})

function AccountPage() {
  return (
    <section aria-labelledby="account-heading" className="flex flex-col items-center gap-xl">
      <h1 id="account-heading" className="type-headline-lg">
        {strings.pages.account}
      </h1>
      <UserProfile routing="path" path="/account" />
      <DeleteAccount />
    </section>
  )
}
