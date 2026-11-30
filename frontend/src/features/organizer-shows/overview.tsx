import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'

import { venuesReadVenueOptions } from '@/client/@tanstack/react-query.gen'
import type { OrganizerShow } from '@/client/types.gen'
import { Button, buttonVariants } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { errorText } from '@/lib/errors'
import { formatRupees, formatShowTime } from '@/lib/format'
import { strings } from '@/strings'

import { CancelShow } from './cancel-show'
import { PosterSection } from './poster-section'
import { Sales } from './sales'

const text = strings.organizerShows

function Detail({ name, children }: { name: string; children: React.ReactNode }) {
  return (
    <div>
      <dt className="type-label-sm text-muted-foreground">{name}</dt>
      <dd className="type-body-md">{children}</dd>
    </div>
  )
}

function Venue({ venueId }: { venueId: string }) {
  const { data, error, refetch } = useQuery({
    ...venuesReadVenueOptions({ path: { venueId } }),
    staleTime: 60_000,
  })
  if (data) return `${data.name}, ${data.city}`
  if (!error) return <Skeleton className="h-4 w-40" />
  return (
    <div className="flex flex-wrap items-center gap-md">
      <p role="alert" className="text-destructive">
        {errorText(error)}
      </p>
      <Button variant="secondary" onClick={() => void refetch()}>
        {strings.failures.other.tryAgain}
      </Button>
    </div>
  )
}

function Blocks({ blocks }: { blocks: OrganizerShow['blocks'] }) {
  return (
    <table className="w-full text-left wrap-break-word">
      <caption className="pb-sm text-left type-headline-sm">{text.blocks}</caption>
      <thead className="type-label-sm text-muted-foreground">
        <tr>
          <th scope="col" className="py-xs pr-sm">
            {text.block}
          </th>
          <th scope="col" className="py-xs pr-sm text-right">
            {text.seats}
          </th>
          <th scope="col" className="py-xs text-right">
            {text.price}
          </th>
        </tr>
      </thead>
      <tbody>
        {blocks.map((block) => (
          <tr key={block.id} className="border-t border-border">
            <th scope="row" className="py-sm pr-sm">
              {block.name}
            </th>
            <td className="py-sm pr-sm text-right type-label-md">
              {block.rowCount} × {block.seatsPerRow}
            </td>
            <td className="py-sm text-right type-label-md">{formatRupees(block.price)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

// One Show as its Organizer reads it.
export function Overview({ show }: { show: OrganizerShow }) {
  const params = { showId: show.id }
  const cancelled = show.status === 'cancelled'
  return (
    <article aria-labelledby="own-show-heading" className="flex flex-col gap-xl wrap-break-word">
      <header className="flex flex-col gap-sm">
        <h1 id="own-show-heading" className="type-headline-lg">
          {show.name}
        </h1>
        <p className="type-body-md">{show.performer}</p>
        {cancelled && <p className="type-body-md text-destructive">{text.cancelled}</p>}
      </header>
      <div className="flex flex-wrap gap-md">
        <Link
          to="/organizer/shows/$showId/edit"
          params={params}
          className={buttonVariants({ variant: 'secondary' })}
        >
          {text.edit}
        </Link>
        <Link
          to="/organizer/shows/$showId/buyers"
          params={params}
          className={buttonVariants({ variant: 'secondary' })}
        >
          {text.buyers}
        </Link>
        <CancelShow showId={show.id} cancelled={cancelled} />
      </div>
      <dl className="grid gap-lg rounded-lg border border-border bg-surface p-lg lg:grid-cols-4">
        <Detail name={text.venue}>
          <Venue venueId={show.venueId} />
        </Detail>
        <Detail name={text.when}>{formatShowTime(show.startsAt)}</Detail>
        <Detail name={text.bookingOpens}>{formatShowTime(show.bookingOpensAt)}</Detail>
        <Detail name={text.bookingCloses}>{formatShowTime(show.bookingClosesAt)}</Detail>
        <Detail name={text.refundDeadline}>{formatShowTime(show.refundDeadline)}</Detail>
        <Detail name={text.ticketLimit}>{show.ticketLimit}</Detail>
        <Detail name={text.queue}>{show.queueEnabled ? text.queueOn : text.queueOff}</Detail>
      </dl>
      {show.description && <p className="max-w-prose whitespace-pre-line">{show.description}</p>}
      <Sales showId={show.id} />
      <div className="grid items-start gap-xl lg:grid-cols-3">
        <div className="overflow-x-auto rounded-lg border border-border bg-surface p-lg lg:col-span-2">
          <Blocks blocks={show.blocks} />
        </div>
        <div className="rounded-lg border border-border bg-surface p-lg">
          <PosterSection showId={show.id} name={show.name} cancelled={cancelled} />
        </div>
      </div>
    </article>
  )
}
