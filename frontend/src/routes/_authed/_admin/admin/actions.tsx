import { createFileRoute, redirect } from '@tanstack/react-router'
import { z } from 'zod'

import { Actions } from '@/features/admin/actions'
import { actionsOptions, type Target } from '@/features/admin/queries'
import { TableSkeleton } from '@/features/admin/skeletons'
import { ApiError } from '@/lib/errors'
import { pageHead } from '@/lib/page-head'
import { strings } from '@/strings'

const search = z.object({
  after: z.string().optional().catch(undefined),
  targetType: z
    .enum(['account', 'organizer_profile', 'show', 'payment'])
    .optional()
    .catch(undefined),
  targetId: z.guid().optional().catch(undefined),
})

// The two filters only go together (low-level 2); one alone is dropped.
function targetOf({ targetType, targetId }: Target): Target {
  return targetType && targetId ? { targetType, targetId } : {}
}

export const Route = createFileRoute('/_authed/_admin/admin/actions')({
  validateSearch: search,
  loaderDeps: ({ search }) => search,
  loader: async ({ context, deps }) => {
    try {
      await context.queryClient.ensureQueryData(actionsOptions(deps.after, targetOf(deps)))
    } catch (error) {
      // A cursor the API refuses shows the first page, not an error (3.17).
      if (deps.after && error instanceof ApiError && error.errors.some((e) => e.field === 'cursor'))
        throw redirect({ to: '/admin/actions', search: targetOf(deps), replace: true })
      throw error
    }
  },
  head: () => pageHead(strings.pages.adminActions),
  pendingComponent: TableSkeleton,
  component: AdminActions,
})

function AdminActions() {
  const params = Route.useSearch()
  return (
    <div className="flex flex-col gap-lg">
      <h1 className="type-headline-lg">{strings.pages.adminActions}</h1>
      <Actions after={params.after} target={targetOf(params)} />
    </div>
  )
}
