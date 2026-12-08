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

// The hero's frame, its padding and its poster column, shared with the box that holds its place while it loads. On a
// phone the text sets the height: the frame's minimum is the hero's measured height there (339 px, 8 Dec).
const frame =
  'relative isolate flex min-h-85 flex-col justify-center overflow-hidden rounded-lg border border-border bg-surface lg:min-h-0'
const body = 'flex gap-lg p-lg lg:gap-2xl lg:p-2xl'
const posterColumn = 'w-28 shrink-0 lg:order-last lg:w-72'

// The soonest Show across the top: the first of what the filters match, so a chosen city shows its own. The last one
// stays while the next answer is on its way. It only adds to the page: when it cannot be read, the list below says why.
export function FeaturedShow({ search }: { search: ShowSearch }) {
  const { data, isPending, isFetching } = useShows({ ...search, page: undefined }, { quiet: true })
  const loading = isPending && isFetching
  // The same two times as the list below: no flash for a fast answer.
  const skeleton = useDelayedPending(loading)
  // The box takes the hero's size from the first frame, so nothing below it moves when the answer arrives (CLS,
  // frontend design 9); it pulses only once the wait passes those times.
  if (loading || skeleton) return <FeaturedShowPlaceholder pulse={skeleton} />
  const show = data?.data[0]
  if (!show) return null
  return (
    <section aria-label={strings.showList.next} className={frame}>
      <PosterBackdrop url={show.posterUrl} />
      <div className={body}>
        <div className={posterColumn}>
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

// The hero's shape with no content: the poster box sets its height on wide screens, the lines on narrow ones.
// Before the pulse starts its lines are empty boxes, not skeletons: a fast answer shows no skeleton at all.
function FeaturedShowPlaceholder({ pulse }: { pulse: boolean }) {
  const Line = pulse ? Skeleton : 'div'
  return (
    <div aria-hidden="true" className={frame}>
      <div className={body}>
        <div className={posterColumn}>
          <div className="aspect-3/4 rounded-lg bg-surface-raised" />
        </div>
        <div className="flex min-w-0 flex-1 flex-col justify-center gap-sm">
          <Line className="h-10 w-3/4 lg:h-16" />
          <Line className="h-7 w-1/2" />
          <Line className="h-5 w-2/5" />
          <Line className="h-6 w-3/5" />
          <Line className="h-5 w-1/4" />
          <Line className="mt-sm h-12 w-32" />
        </div>
      </div>
    </div>
  )
}
