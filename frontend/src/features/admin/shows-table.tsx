import { useSuspenseQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'

import { Pagination } from '@/components/pagination'
import { buttonVariants } from '@/components/ui/button'
import { formatShowTime } from '@/lib/format'
import { strings } from '@/strings'

import { showsOptions } from './queries'
import { Nothing, Table } from './table'

const text = strings.admin.shows
const columns = strings.organizerShows

export function AllShows({ page }: { page: number | undefined }) {
  const { data } = useSuspenseQuery(showsOptions(page))
  return (
    <div className="flex flex-col items-start gap-lg">
      {data.total === 0 ? (
        <Nothing title={text.empty} />
      ) : (
        <Table headings={[columns.show, columns.when, columns.status, text.organizer]}>
          {data.data.map((show) => (
            <tr key={show.id} className="border-t border-border align-top">
              <th scope="row" className="py-sm pr-sm">
                <Link
                  to="/admin/shows/$showId"
                  params={{ showId: show.id }}
                  className={buttonVariants({ variant: 'link', size: 'inline' })}
                >
                  {show.name}
                </Link>
                <p className="font-normal text-muted-foreground">
                  {show.venue.name}, {show.venue.city}
                </p>
              </th>
              <td className="py-sm pr-sm type-label-md">{formatShowTime(show.startsAt)}</td>
              <td className="py-sm pr-sm type-label-md">{columns.statuses[show.status]}</td>
              <td className="py-sm">
                {show.organizerDeleted ? text.organizerDeleted : text.organizerActive}
              </td>
            </tr>
          ))}
        </Table>
      )}
      <Pagination
        page={data.page}
        last={data.totalPages}
        summary={strings.admin.pageOf(data.page, data.totalPages, data.total)}
      />
    </div>
  )
}
