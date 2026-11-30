import { Link } from '@tanstack/react-router'

import type { NumberedPageShowCard } from '@/client/types.gen'
import { Pagination } from '@/components/pagination'
import { buttonVariants } from '@/components/ui/button'
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyTitle,
} from '@/components/ui/empty'
import { formatShowTime } from '@/lib/format'
import { strings } from '@/strings'

const text = strings.organizerShows

export function ShowsTable({ answer }: { answer: NumberedPageShowCard }) {
  if (answer.total === 0) {
    return (
      <Empty>
        <EmptyHeader>
          <EmptyTitle>{text.emptyTitle}</EmptyTitle>
          <EmptyDescription>{text.emptyText}</EmptyDescription>
        </EmptyHeader>
        <EmptyContent>
          <Link to="/organizer/shows/new" className={buttonVariants()}>
            {text.create}
          </Link>
        </EmptyContent>
      </Empty>
    )
  }
  return (
    <>
      <div className="flex justify-end">
        <Link to="/organizer/shows/new" className={buttonVariants()}>
          {text.createAnother}
        </Link>
      </div>
      <div className="w-full overflow-x-auto rounded-lg border border-border bg-surface px-lg py-sm">
        <table className="w-full min-w-120 text-left wrap-break-word">
          <thead className="type-label-sm text-muted-foreground">
            <tr>
              <th scope="col" className="py-xs pr-sm">
                {text.show}
              </th>
              <th scope="col" className="py-xs pr-sm">
                {text.when}
              </th>
              <th scope="col" className="py-xs text-right">
                {text.status}
              </th>
            </tr>
          </thead>
          <tbody>
            {answer.data.map((show) => (
              <tr key={show.id} className="border-t border-border align-top">
                <th scope="row" className="py-sm pr-sm">
                  <Link
                    to="/organizer/shows/$showId"
                    params={{ showId: show.id }}
                    className={buttonVariants({ variant: 'link', size: 'inline' })}
                  >
                    {show.name}
                  </Link>
                  <p className="type-body-sm font-normal text-muted-foreground">
                    {show.venue.name}, {show.venue.city}
                  </p>
                </th>
                <td className="py-sm pr-sm type-label-md">{formatShowTime(show.startsAt)}</td>
                <td className="py-sm text-right">
                  <span className="inline-block rounded-full border border-border bg-surface-raised px-md py-xs type-label-lg whitespace-nowrap">
                    {text.statuses[show.status]}
                  </span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <Pagination
        page={answer.page}
        last={answer.totalPages}
        summary={strings.showList.pageOf(answer.page, answer.totalPages, answer.total)}
      />
    </>
  )
}
