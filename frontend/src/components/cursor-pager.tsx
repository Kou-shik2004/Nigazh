import { Link } from '@tanstack/react-router'

import { buttonVariants } from '@/components/ui/button'
import { strings } from '@/strings'

// One cursor page at a time (frontend design 4, Long lists): the cursor is `?after=`, pushed, so Back returns to the
// page before. The rest of the search is kept.
export function CursorPager({
  after,
  nextCursor,
}: {
  after: string | undefined
  nextCursor: string | null
}) {
  const turn = buttonVariants({ variant: 'secondary' })
  const to = (cursor: string | undefined) => (previous: object) => ({ ...previous, after: cursor })
  return (
    <div className="flex flex-wrap gap-md">
      {after && (
        <Link to="." search={to(undefined)} className={turn}>
          {strings.pagination.first}
        </Link>
      )}
      {nextCursor && (
        <Link to="." search={to(nextCursor)} className={turn}>
          {strings.pagination.next}
        </Link>
      )}
    </div>
  )
}
