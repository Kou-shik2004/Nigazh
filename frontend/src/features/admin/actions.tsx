import { useSuspenseQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'

import type { AdminAction } from '@/client/types.gen'
import { CursorPager } from '@/components/cursor-pager'
import { buttonVariants } from '@/components/ui/button'
import { formatShowTime } from '@/lib/format'
import { strings } from '@/strings'

import { HistoryLink } from './history-link'
import { actionsOptions, type Target } from './queries'
import { Nothing, Table } from './table'

const text = strings.admin.actions
// Enough of an ID to tell two rows apart.
const short = (id: string) => id.slice(0, 8)

// The record holds a change as `{ old, new }` per field; anything else is shown as it is stored.
function describe(value: unknown): string {
  if (typeof value === 'object' && value !== null && 'old' in value && 'new' in value) {
    return `${JSON.stringify(value.old)} → ${JSON.stringify(value.new)}`
  }
  return JSON.stringify(value)
}

function TargetCell({ action }: { action: AdminAction }) {
  return (
    <div className="flex flex-col items-start gap-xs">
      <p>
        {text.targets[action.targetType]} {short(action.targetId)}
      </p>
      {action.targetType === 'show' && (
        <Link
          to="/admin/shows/$showId"
          params={{ showId: action.targetId }}
          className={buttonVariants({ variant: 'link', size: 'inline' })}
        >
          {text.openShow}
        </Link>
      )}
      <HistoryLink targetType={action.targetType} targetId={action.targetId} />
    </div>
  )
}

export function Actions({ after, target }: { after: string | undefined; target: Target }) {
  const { data } = useSuspenseQuery(actionsOptions(after, target))
  return (
    <div className="flex flex-col items-start gap-lg">
      {target.targetType && target.targetId && (
        <>
          <h2 className="type-headline-sm">
            {text.historyOf(text.targets[target.targetType], short(target.targetId))}
          </h2>
          <Link
            to="/admin/actions"
            search={{}}
            className={buttonVariants({ variant: 'secondary' })}
          >
            {text.all}
          </Link>
        </>
      )}
      {data.data.length === 0 ? (
        <Nothing title={text.empty} />
      ) : (
        <Table headings={[text.when, text.action, text.target, text.changes]}>
          {data.data.map((action) => (
            <tr key={action.id} className="border-t border-border align-top">
              <td className="py-sm pr-sm">{formatShowTime(action.createdAt)}</td>
              <th scope="row" className="py-sm pr-sm">
                {text.kinds[action.kind]}
              </th>
              <td className="py-sm pr-sm">
                <TargetCell action={action} />
              </td>
              <td className="py-sm">
                {Object.entries(action.changes).map(([field, value]) => (
                  <p key={field}>
                    {field}: {describe(value)}
                  </p>
                ))}
              </td>
            </tr>
          ))}
        </Table>
      )}
      <CursorPager after={after} nextCursor={data.nextCursor} />
    </div>
  )
}
