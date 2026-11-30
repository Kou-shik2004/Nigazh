import { Link } from '@tanstack/react-router'

import { buttonVariants } from '@/components/ui/button'
import { strings } from '@/strings'

const link = `${buttonVariants({ variant: 'secondary' })} aria-[current=page]:bg-surface-raised aria-[current=page]:border-primary`

export function AdminNav() {
  return (
    <nav aria-label={strings.admin.nav} className="flex flex-wrap gap-sm">
      <Link to="/admin/organizer-profiles" className={link}>
        {strings.admin.profiles.link}
      </Link>
      <Link to="/admin/accounts" className={link}>
        {strings.admin.accounts.link}
      </Link>
      <Link to="/admin/shows" className={link}>
        {strings.admin.shows.link}
      </Link>
      <Link to="/admin/failed-refunds" className={link}>
        {strings.admin.refunds.link}
      </Link>
      <Link to="/admin/actions" className={link}>
        {strings.admin.actions.link}
      </Link>
    </nav>
  )
}
