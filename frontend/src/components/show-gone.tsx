import { type ErrorComponentProps, Link } from '@tanstack/react-router'

import { RouteError } from '@/components/route-error'
import { buttonVariants } from '@/components/ui/button'
import { Empty, EmptyContent, EmptyHeader, EmptyTitle } from '@/components/ui/empty'
import { ApiError } from '@/lib/errors'
import { strings } from '@/strings'

// The error screen of a page about one Show: a Show that is gone (or another Organizer's, 3.23) is said inside the
// page (frontend design 4, the not-found row); an address that holds no Show ID reads the same. Anything else is the
// route error page.
export function ShowError(props: ErrorComponentProps) {
  const { error } = props
  const gone =
    error instanceof ApiError &&
    (error.code === 'SHOW_NOT_FOUND' || error.errors.some((item) => item.field === 'showId'))
  if (!gone) return <RouteError {...props} />
  return (
    <Empty>
      <EmptyHeader>
        <EmptyTitle level={1}>{strings.showGone.title}</EmptyTitle>
      </EmptyHeader>
      <EmptyContent>
        <Link to="/shows" className={buttonVariants({ variant: 'secondary' })}>
          {strings.showGone.action}
        </Link>
      </EmptyContent>
    </Empty>
  )
}
