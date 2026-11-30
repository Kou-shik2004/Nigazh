import { ArrowCounterClockwiseIcon } from '@phosphor-icons/react/dist/csr/ArrowCounterClockwise'
import { CalendarBlankIcon } from '@phosphor-icons/react/dist/csr/CalendarBlank'
import { MapPinIcon } from '@phosphor-icons/react/dist/csr/MapPin'
import { TicketIcon } from '@phosphor-icons/react/dist/csr/Ticket'

import type { ShowDetail } from '@/client/types.gen'
import { Poster } from '@/components/poster'
import { PosterBackdrop } from '@/components/poster-backdrop'
import { Card } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { formatRupees, formatShowTime } from '@/lib/format'
import { strings } from '@/strings'

import { BookingAction } from './booking-action'

function Fact({
  icon: Icon,
  name,
  children,
}: {
  icon: typeof MapPinIcon
  name: string
  children: React.ReactNode
}) {
  return (
    <div className="flex items-start gap-md">
      <Icon className="mt-0.5 size-5 shrink-0 text-primary" aria-hidden="true" />
      <div className="min-w-0">
        <dt className="type-body-sm text-muted-foreground">{name}</dt>
        <dd className="type-body-md">{children}</dd>
      </div>
    </div>
  )
}

// The Blocks in the order the seat map stacks them, under the same Stage.
function Prices({ show }: { show: ShowDetail }) {
  return (
    <section className="flex flex-col gap-md">
      <h2 className="type-headline-md">{strings.showPage.prices}</h2>
      <div aria-hidden="true" className="flex flex-col items-center gap-xs">
        <span className="h-1.5 w-1/3 rounded-full bg-primary" />
        <span className="type-body-sm text-muted-foreground">{strings.seatMap.stage}</span>
      </div>
      <table className="w-full border-separate border-spacing-y-2 text-left">
        <thead className="sr-only">
          <tr>
            <th scope="col">{strings.showPage.block}</th>
            <th scope="col">{strings.showPage.price}</th>
          </tr>
        </thead>
        <tbody>
          {show.blocks.map((block) => (
            <tr key={block.id} className="bg-surface">
              <th scope="row" className="rounded-l-md p-lg wrap-break-word">
                {block.name}
              </th>
              <td className="rounded-r-md p-lg text-right type-label-md">
                {formatRupees(block.price)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  )
}

// Everything the Organizer typed is drawn as text, never as markup (coverage 06, item 12).
export function ShowPage({ show }: { show: ShowDetail }) {
  const text = strings.showPage
  // Compared only, never added: the shown price is the API's own string.
  const cheapest = show.blocks
    .map((block) => block.price)
    .toSorted((a, b) => Number(a) - Number(b))[0]
  return (
    <article aria-labelledby="show-heading" className="flex flex-col gap-2xl">
      <header className="stage-glow relative isolate overflow-hidden rounded-lg border border-border bg-surface">
        <PosterBackdrop url={show.poster?.small ?? null} />
        <div className="flex flex-col items-center gap-xl p-xl text-center lg:flex-row lg:items-end lg:p-2xl lg:text-left">
          <div className="w-48 shrink-0 lg:w-64">
            <Poster
              key={show.poster?.large}
              url={show.poster?.large ?? null}
              alt={text.posterOf(show.name)}
              eager
            />
          </div>
          <div className="flex min-w-0 flex-col gap-sm wrap-break-word">
            <h1 id="show-heading" className="type-headline-lg lg:type-display">
              {show.name}
            </h1>
            <p className="type-body-md">{show.performer}</p>
          </div>
        </div>
      </header>
      {/* The booking panel comes last, so on a phone it stays at the bottom of the screen while the page scrolls. */}
      <div className="grid gap-2xl lg:grid-cols-3">
        <div className="flex min-w-0 flex-col gap-2xl wrap-break-word lg:col-span-2">
          <dl className="grid gap-lg lg:grid-cols-2">
            <Fact icon={CalendarBlankIcon} name={text.when}>
              <span className="type-label-md">{formatShowTime(show.startsAt)}</span>
            </Fact>
            <Fact icon={MapPinIcon} name={text.where}>
              {show.venue.name}, {show.venue.city}
            </Fact>
            <Fact icon={TicketIcon} name={text.limit}>
              {text.limitText(show.ticketLimit)}
            </Fact>
            <Fact icon={ArrowCounterClockwiseIcon} name={text.refunds}>
              {text.refundsText(formatShowTime(show.refundDeadline))}
            </Fact>
          </dl>
          {show.description && (
            <p className="max-w-prose whitespace-pre-line">{show.description}</p>
          )}
          <Prices show={show} />
        </div>
        <div className="sticky bottom-sm self-end rounded-lg shadow-lift lg:top-lg lg:bottom-auto lg:self-start lg:shadow-none">
          <Card variant="raised">
            {cheapest && (
              <p className="type-headline-sm">
                {strings.showList.fromPrice(formatRupees(cheapest))}
              </p>
            )}
            <BookingAction show={show} />
          </Card>
        </div>
      </div>
    </article>
  )
}

// The page's own shape: the header with a Poster box, then lines.
export function ShowPageSkeleton() {
  return (
    <div aria-busy="true" className="flex flex-col gap-2xl">
      <div className="flex flex-col items-center gap-xl lg:flex-row lg:items-end">
        <div className="w-48 lg:w-64">
          <Skeleton className="aspect-3/4" />
        </div>
        <Skeleton className="h-14 w-2/3" />
      </div>
      <div className="flex flex-col gap-md">
        <Skeleton className="h-4 w-2/3" />
        <Skeleton className="h-11 w-1/2" />
      </div>
    </div>
  )
}
