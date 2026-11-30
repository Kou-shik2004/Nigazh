import { createFileRoute, redirect } from '@tanstack/react-router'
import { z } from 'zod'

import { FailedRefunds } from '@/features/admin/failed-refunds'
import { failedRefundsOptions } from '@/features/admin/queries'
import { TableSkeleton } from '@/features/admin/skeletons'
import { ApiError } from '@/lib/errors'
import { pageHead } from '@/lib/page-head'
import { strings } from '@/strings'

export const Route = createFileRoute('/_authed/_admin/admin/failed-refunds')({
  validateSearch: z.object({ after: z.string().optional().catch(undefined) }),
  loaderDeps: ({ search }) => search,
  loader: async ({ context, deps }) => {
    try {
      await context.queryClient.ensureQueryData(failedRefundsOptions(deps.after))
    } catch (error) {
      // A cursor the API refuses shows the first page, not an error (3.17).
      if (deps.after && error instanceof ApiError && error.errors.some((e) => e.field === 'cursor'))
        throw redirect({ to: '/admin/failed-refunds', search: {}, replace: true })
      throw error
    }
  },
  head: () => pageHead(strings.pages.failedRefunds),
  pendingComponent: TableSkeleton,
  component: AdminFailedRefunds,
})

function AdminFailedRefunds() {
  const { after } = Route.useSearch()
  return (
    <div className="flex flex-col gap-lg">
      <h1 className="type-headline-lg">{strings.pages.failedRefunds}</h1>
      <FailedRefunds after={after} />
    </div>
  )
}
