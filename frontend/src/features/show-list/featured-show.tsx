import { Link } from '@tanstack/react-router'

import { Poster } from '@/components/poster'
import { PosterBackdrop } from '@/components/poster-backdrop'
import { buttonVariants } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { formatRupees, formatShowTime } from '@/lib/format'
import { useDelayedPending } from '@/lib/use-delayed-pending'
import { strings } from '@/strings'

import type { ShowSearch } from './search'
import { useShows } from './use-shows'

// The soonest Show across the top: the first of what the filters match, so a chosen city shows its own. The last one
// stays while the next answer is on its way. It only adds to the page: when it cannot be read, the list below says why.
export function FeaturedShow({ search }: { search: ShowSearch }) {
  const { data, isPending, isFetching } = useShows({ ...search, page: undefined }, { quiet: true })
  // The same two times as the list below: no flash for a fast answer.
  const skeleton = useDelayedPending(isPending && isFetching)
  if (skeleton) return <Skeleton className="h-80" />
  const show = data?.data[0]
  if (!show) return null
  return (
    <section
      aria-label={strings.showList.next}
      className="relative isolate overflow-hidden rounded-lg border border-border bg-surface"
    >
      <PosterBackdrop url={show.posterUrl} />
      <div className="flex gap-lg p-lg lg:gap-2xl lg:p-2xl">
        <div className="w-28 shrink-0 lg:order-last lg:w-72">
          <Poster key={show.posterUrl} url={show.posterUrl} alt="" eager />
        </div>
        <div className="flex min-w-0 flex-1 flex-col items-start justify-center gap-sm wrap-break-word">
          <h2 className="type-headline-lg lg:type-display">{show.name}</h2>
          <p className="type-headline-sm">{show.performer}</p>
          <p className="type-label-md">{formatShowTime(show.startsAt)}</p>
          <p className="type-body-md text-muted-foreground">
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
