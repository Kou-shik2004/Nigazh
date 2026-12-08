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
      <UserProfile
        routing="path"
        path="/account"
        // Clerk mounts its card once its own code has loaded; until then this box holds the card's place, so the section
        // below does not drop by 700 px (CLS, frontend design 9). Clerk's card is 704 px tall at every width and at most
        // 880 px wide (measured on production, 8 Dec).
        fallback={
          <div
            aria-hidden="true"
            className="h-176 w-full max-w-220 rounded-lg border border-border bg-surface"
          />
        }
      />
      <DeleteAccount />
    </section>
  )
}
