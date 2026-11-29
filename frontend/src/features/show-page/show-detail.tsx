import type { ShowDetail } from '@/client/types.gen'
import { Poster } from '@/components/poster'
import { Skeleton } from '@/components/ui/skeleton'
import { formatRupees, formatShowTime } from '@/lib/format'
import { strings } from '@/strings'

import { BookingAction } from './booking-action'

const layout = 'grid gap-xl lg:grid-cols-3'
const posterColumn = 'w-full max-w-prose justify-self-center'

function Prices({ show }: { show: ShowDetail }) {
  return (
    <table className="w-full text-left">
      <caption className="pb-sm text-left type-headline-sm">{strings.showPage.prices}</caption>
      <thead className="type-label-sm text-muted-foreground">
        <tr>
          <th scope="col" className="py-xs">
            {strings.showPage.block}
          </th>
          <th scope="col" className="py-xs text-right">
            {strings.showPage.price}
          </th>
        </tr>
      </thead>
      <tbody>
        {show.blocks.map((block) => (
          <tr key={block.id} className="border-t border-border">
            <th scope="row" className="py-sm wrap-break-word">
              {block.name}
            </th>
            <td className="py-sm text-right type-label-md">{formatRupees(block.price)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

// Everything the Organizer typed is drawn as text, never as markup (coverage 06, item 12).
export function ShowPage({ show }: { show: ShowDetail }) {
  return (
    <article aria-labelledby="show-heading" className={layout}>
      <div className={posterColumn}>
        <Poster
          key={show.poster?.large}
          url={show.poster?.large ?? null}
          alt={strings.showPage.posterOf(show.name)}
          eager
        />
      </div>
      <div className="flex min-w-0 flex-col gap-xl wrap-break-word lg:col-span-2">
        <header className="flex flex-col gap-sm">
          <h1 id="show-heading" className="type-headline-lg lg:type-display-sm">
            {show.name}
          </h1>
          <p className="type-body-md">{show.performer}</p>
        </header>
        <dl className="flex flex-col gap-sm type-label-md">
          <div>
            <dt className="type-label-sm text-muted-foreground">{strings.showPage.when}</dt>
            <dd>{formatShowTime(show.startsAt)}</dd>
          </div>
          <div>
            <dt className="type-label-sm text-muted-foreground">{strings.showPage.where}</dt>
            <dd>
              {show.venue.name}, {show.venue.city}
            </dd>
          </div>
        </dl>
        <BookingAction show={show} />
        {show.description && <p className="max-w-prose whitespace-pre-line">{show.description}</p>}
        <Prices show={show} />
      </div>
    </article>
  )
}

// The page's own shape: a Poster box of fixed size and the header's lines.
export function ShowPageSkeleton() {
  return (
    <div aria-busy="true" className={layout}>
      <div className={posterColumn}>
        <Skeleton className="aspect-3/4" />
      </div>
      <div className="flex flex-col gap-md lg:col-span-2">
        <Skeleton className="h-14" />
        <Skeleton className="h-4 w-2/3" />
        <Skeleton className="h-11 w-1/2" />
      </div>
    </div>
  )
}
