import { createFileRoute } from '@tanstack/react-router'
import { z } from 'zod'

import { Accounts, EmailSearch } from '@/features/admin/accounts'
import { accountsOptions } from '@/features/admin/queries'
import { TableSkeleton } from '@/features/admin/skeletons'
import { pageHead } from '@/lib/page-head'
import { strings } from '@/strings'

// The search and the page number are in the URL (frontend design 3, F10).
const search = z.object({
  email: z.string().min(1).max(254).optional().catch(undefined),
  page: z.int().min(2).max(1_000_000).optional().catch(undefined),
})

export const Route = createFileRoute('/_authed/_admin/admin/accounts')({
  head: () => pageHead(strings.pages.adminAccounts),
  validateSearch: search,
  loaderDeps: ({ search }) => search,
  loader: ({ context, deps }) =>
    context.queryClient.ensureQueryData(accountsOptions(deps.email, deps.page)),
  pendingComponent: TableSkeleton,
  component: AdminAccounts,
})

function AdminAccounts() {
  const { email, page } = Route.useSearch()
  const navigate = Route.useNavigate()
  return (
    <div className="flex flex-col gap-lg">
      <h1 className="type-headline-lg">{strings.pages.adminAccounts}</h1>
      {/* A new search starts at the first page. */}
      <EmailSearch
        email={email ?? ''}
        onChange={(next) => void navigate({ search: { email: next }, replace: true })}
      />
      <Accounts email={email} page={page} />
    </div>
  )
}
