import { Link } from '@tanstack/react-router'

import type { BrowseCard } from '@/client/types.gen'
import { Poster } from '@/components/poster'
import { DateTab } from '@/components/ui/date-tab'
import { Skeleton } from '@/components/ui/skeleton'
import { formatRupees, formatShowDay, formatShowTime } from '@/lib/format'
import { strings } from '@/strings'

// DESIGN.md, Layout: a grid of Posters, 2 across on a phone and 4 from 900 px.
const grid = 'grid grid-cols-2 gap-x-md gap-y-xl lg:grid-cols-4 lg:gap-x-lg'

export function ShowCards({ shows }: { shows: BrowseCard[] }) {
  return (
    <ul className={grid}>
      {shows.map((show) => (
        <li key={show.id} className="group relative flex min-w-0 flex-col gap-xs wrap-break-word">
          {/* The card lifts and its Poster zooms under the pointer (Interaction states). */}
          <div className="relative mb-xs overflow-hidden rounded-lg transition-all group-hover:-translate-y-1 group-hover:shadow-lift">
            <div className="transition-transform duration-250 group-hover:scale-104">
              {/* No alt text: the card says the Show's name already (frontend design 9). */}
              <Poster key={show.posterUrl} url={show.posterUrl} alt="" />
            </div>
            <DateTab dateTime={show.startsAt} className="absolute top-sm left-sm">
              {formatShowDay(show.startsAt)}
            </DateTab>
          </div>
          <h2 className="type-headline-sm group-hover:text-primary lg:type-headline-md">
            {/* The link covers the whole card, so a press anywhere on it opens the Show (standard 11, F11). */}
            <Link
              to="/shows/$showId"
              params={{ showId: show.id }}
              className="rounded-sm after:absolute after:inset-0"
            >
              {show.name}
            </Link>
          </h2>
          <p className="type-body-sm">{show.performer}</p>
          <p className="type-label-sm text-muted-foreground">{formatShowTime(show.startsAt)}</p>
          <p className="type-body-sm text-muted-foreground">
            {show.venue.name}, {show.venue.city}
          </p>
          <p className="type-label-md">
            {strings.showList.fromPrice(formatRupees(show.fromPrice))}
          </p>
        </li>
      ))}
    </ul>
  )
}

// The list's own shape: a Poster box and two lines of text for each card.
// `pulse` off: the same boxes, empty and still, to hold the list's place before the wait is long enough to show it.
export function ShowCardsSkeleton({ pulse = true }: { pulse?: boolean }) {
  const Box = pulse ? Skeleton : 'div'
  return (
    <ul aria-hidden="true" className={grid}>
      {[0, 1, 2, 3].map((slot) => (
        <li key={slot} className="flex flex-col gap-sm">
          <Box className="aspect-3/4" />
          <Box className="h-8" />
          <Box className="h-4 w-2/3" />
        </li>
      ))}
    </ul>
  )
}
