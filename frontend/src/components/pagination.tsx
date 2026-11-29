import { Link } from '@tanstack/react-router'

import { buttonVariants } from '@/components/ui/button'
import { strings } from '@/strings'

// Numbered pages (frontend design 4, Long lists), the page number in the URL. Each step is a history entry of its own,
// so Back goes to the page before.
export function Pagination({
  page,
  summary,
  last,
}: {
  page: number
  summary: string
  last: number
}) {
  if (last <= 1) return null
  const to = (next: number) => (previous: object) => ({
    ...previous,
    page: next === 1 ? undefined : next,
  })
  return (
    <nav aria-label={strings.pagination.label} className="flex flex-wrap items-center gap-md">
      {page > 1 && (
        <Link to="." search={to(page - 1)} className={buttonVariants({ variant: 'secondary' })}>
          {strings.pagination.previous}
        </Link>
      )}
      <p className="type-body-sm text-muted-foreground">{summary}</p>
      {page < last && (
        <Link to="." search={to(page + 1)} className={buttonVariants({ variant: 'secondary' })}>
          {strings.pagination.next}
        </Link>
      )}
    </nav>
  )
}
