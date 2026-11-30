import * as Sentry from '@sentry/react'

import type { ShowSales } from '@/client/types.gen'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { formatRupees } from '@/lib/format'
import { strings } from '@/strings'

import { useSalesStream } from './use-sales-stream'

const text = strings.sales
const numbers = new Intl.NumberFormat('en-IN')

function Failed({ onRetry }: { onRetry: () => void }) {
  return (
    <div role="alert" className="flex flex-col items-start gap-sm">
      <p>{text.failed}</p>
      <Button variant="secondary" onClick={onRetry}>
        {text.tryAgain}
      </Button>
    </div>
  )
}

// A headline count. Seats are counted here, never money: the browser adds no prices.
function Tile({ name, value }: { name: string; value: number }) {
  return (
    <div className="rounded-md bg-surface-raised p-lg">
      <dt className="type-body-sm text-muted-foreground">{name}</dt>
      <dd className="type-headline-lg">{numbers.format(value)}</dd>
    </div>
  )
}

function Table({ blocks }: { blocks: ShowSales['blocks'] }) {
  return (
    <>
      {blocks.every((block) => block.sold === 0) && <p>{text.none}</p>}
      <dl className="grid grid-cols-2 gap-md">
        <Tile name={text.seatsSold} value={blocks.reduce((sum, block) => sum + block.sold, 0)} />
        <Tile name={text.seatsLeft} value={blocks.reduce((sum, block) => sum + block.left, 0)} />
      </dl>
      <table aria-labelledby="sales-heading" className="w-full text-left wrap-break-word">
        <thead className="type-label-sm text-muted-foreground">
          <tr>
            <th scope="col" className="py-xs pr-sm">
              {text.block}
            </th>
            <th scope="col" className="py-xs pr-sm text-right">
              {text.sold}
            </th>
            <th scope="col" className="py-xs pr-sm text-right">
              {text.left}
            </th>
            <th scope="col" className="py-xs text-right">
              {text.revenue}
            </th>
          </tr>
        </thead>
        <tbody>
          {blocks.map((block) => (
            <tr key={block.blockId} className="border-t border-border">
              <th scope="row" className="w-1/2 py-sm pr-sm">
                {block.name}
                <progress
                  aria-label={text.soldOf(block.name)}
                  className="sales-meter mt-xs"
                  value={block.sold}
                  max={block.sold + block.left}
                />
              </th>
              <td className="py-sm pr-sm text-right type-label-md">{numbers.format(block.sold)}</td>
              <td className="py-sm pr-sm text-right type-label-md">{numbers.format(block.left)}</td>
              <td className="py-sm text-right type-label-md">{formatRupees(block.revenue)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  )
}

function LiveSales({ showId }: { showId: string }) {
  const { sales, live, read } = useSalesStream(showId)
  return (
    <>
      <output className="flex items-center gap-xs type-label-sm text-muted-foreground">
        {live && <span aria-hidden="true" className="size-2 rounded-full bg-primary" />}
        {live ? text.live : text.paused}
      </output>
      {sales.data ? (
        <Table blocks={sales.data.blocks} />
      ) : sales.isError ? (
        <Failed onRetry={read} />
      ) : (
        <div aria-busy="true">
          <Skeleton className="h-20 w-full" />
        </div>
      )}
    </>
  )
}

// The sales per Block of one Show. It fails alone, with its own "Try again" (frontend design 7).
export function Sales({ showId }: { showId: string }) {
  return (
    <section
      aria-labelledby="sales-heading"
      className="flex flex-col gap-md overflow-x-auto rounded-lg border border-border bg-surface p-lg"
    >
      <h2 id="sales-heading" className="type-headline-sm">
        {text.heading}
      </h2>
      <Sentry.ErrorBoundary fallback={(crash) => <Failed onRetry={() => crash.resetError()} />}>
        <LiveSales key={showId} showId={showId} />
      </Sentry.ErrorBoundary>
    </section>
  )
}
