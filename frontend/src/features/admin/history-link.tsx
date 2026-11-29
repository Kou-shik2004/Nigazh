import { Link } from '@tanstack/react-router'

import type { TargetType } from '@/client/types.gen'
import { buttonVariants } from '@/components/ui/button'
import { strings } from '@/strings'

// One Show's or account's part of the action record (low-level 2).
export function HistoryLink({
  targetType,
  targetId,
}: {
  targetType: TargetType
  targetId: string
}) {
  return (
    <Link
      to="/admin/actions"
      search={{ targetType, targetId }}
      className={buttonVariants({ variant: 'link', size: 'inline' })}
    >
      {strings.admin.history}
    </Link>
  )
}
