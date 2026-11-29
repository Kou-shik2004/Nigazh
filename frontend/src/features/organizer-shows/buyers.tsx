import { useMutation, useSuspenseQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'

import { organizerSalesListBuyers } from '@/client/sdk.gen'
import { Button, buttonVariants } from '@/components/ui/button'
import { Empty, EmptyHeader, EmptyTitle } from '@/components/ui/empty'
import { Spinner } from '@/components/ui/spinner'
import { strings } from '@/strings'

import { buyersOptions } from './queries'

const text = strings.buyers

// A plain link cannot send the token (3.22), so the file is fetched with the client and then saved from memory.
function DownloadCsv({ showId }: { showId: string }) {
  const download = useMutation({
    mutationFn: async () => {
      const { data } = await organizerSalesListBuyers({
        path: { showId },
        headers: { Accept: 'text/csv' },
        parseAs: 'blob',
        throwOnError: true,
      })
      const url = URL.createObjectURL(data as unknown as Blob)
      const link = document.createElement('a')
      link.href = url
      link.download = `buyers-${showId}.csv`
      link.click()
      URL.revokeObjectURL(url)
    },
  })
  return (
    <Button
      variant="secondary"
      disabled={download.isPending}
      focusableWhenDisabled
      aria-busy={download.isPending}
      onClick={() => download.mutate()}
    >
      {download.isPending && <Spinner />}
      {text.download}
    </Button>
  )
}

// One page at a time, so at most 50 rows are on screen (frontend design 4, Long lists). The cursor is in the address,
// pushed, so Back returns to the page before.
export function Buyers({ showId, after }: { showId: string; after: string | undefined }) {
  const { data } = useSuspenseQuery(buyersOptions(showId, after))
  const to = '/organizer/shows/$showId/buyers'
  const params = { showId }
  const turn = buttonVariants({ variant: 'secondary' })
  return (
    <div className="flex flex-col items-start gap-lg">
      <DownloadCsv showId={showId} />
      {data.data.length === 0 ? (
        <Empty>
          <EmptyHeader>
            <EmptyTitle level={2}>{text.empty}</EmptyTitle>
          </EmptyHeader>
        </Empty>
      ) : (
        <table className="w-full table-fixed text-left wrap-break-word">
          <thead className="type-label-sm text-muted-foreground">
            <tr>
              {[text.name, text.email, text.code, text.seats].map((heading) => (
                <th key={heading} scope="col" className="py-xs pr-sm">
                  {heading}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="type-body-sm">
            {data.data.map((buyer) => (
              <tr key={buyer.bookingCode} className="border-t border-border">
                <th scope="row" className="py-sm pr-sm">
                  {buyer.name ?? text.erased}
                </th>
                <td className="py-sm pr-sm">{buyer.email}</td>
                <td className="py-sm pr-sm type-label-md">{buyer.bookingCode}</td>
                <td className="py-sm">
                  {buyer.seats.map((seat) => `${seat.block} ${seat.row}${seat.seat}`).join(', ')}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <div className="flex flex-wrap gap-md">
        {after && (
          <Link to={to} params={params} search={{}} className={turn}>
            {text.first}
          </Link>
        )}
        {data.nextCursor && (
          <Link to={to} params={params} search={{ after: data.nextCursor }} className={turn}>
            {text.next}
          </Link>
        )}
      </div>
    </div>
  )
}
