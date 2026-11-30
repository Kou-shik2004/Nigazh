import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'

import { Poster } from '@/components/poster'
import { PosterBackdrop } from '@/components/poster-backdrop'
import { buttonVariants } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { formatRupees, formatShowTime } from '@/lib/format'
import { strings } from '@/strings'

import { showListOptions } from './search'

// The soonest Show across the top (the first of the list with no filters, so it stays put while someone searches).
// It only adds to the page: when it cannot be read, the list below says why.
export function FeaturedShow() {
  const { data, isPending } = useQuery({ ...showListOptions({}), throwOnError: false })
  if (isPending) return <Skeleton className="h-80" />
  const show = data?.data[0]
  if (!show) return null
  return (
    <section
      aria-label={strings.showList.next}
      className="relative isolate overflow-hidden rounded-lg border border-border bg-surface"
    >
      <PosterBackdrop url={show.posterUrl} />
      <div className="flex gap-lg p-lg lg:gap-2xl lg:p-2xl">
        <div className="w-28 shrink-0 self-center lg:order-last lg:w-64">
          <Poster key={show.posterUrl} url={show.posterUrl} alt="" eager />
        </div>
        <div className="flex min-w-0 flex-1 flex-col items-start justify-center gap-sm wrap-break-word">
          <h2 className="type-headline-lg lg:type-display">{show.name}</h2>
          <p className="type-body-md">{show.performer}</p>
          <p className="type-label-md">{formatShowTime(show.startsAt)}</p>
          <p className="type-body-sm text-muted-foreground">
            {show.venue.name}, {show.venue.city}
          </p>
          <p className="type-label-md">
            {strings.showList.fromPrice(formatRupees(show.fromPrice))}
          </p>
          <Link
            to="/shows/$showId"
            params={{ showId: show.id }}
            className={buttonVariants({ size: 'lg', className: 'mt-sm' })}
          >
            {strings.showList.book}
          </Link>
        </div>
      </div>
    </section>
  )
}
