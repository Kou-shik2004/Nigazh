import { Link } from '@tanstack/react-router'

import type { BrowseCard } from '@/client/types.gen'
import { Poster } from '@/components/poster'
import { DateTab } from '@/components/ui/date-tab'
import { Skeleton } from '@/components/ui/skeleton'
import { formatShowDay, formatShowTime } from '@/lib/format'

// DESIGN.md, Layout: a grid of Posters, 2 across on a phone and 4 from 900 px.
const grid = 'grid grid-cols-2 gap-md lg:grid-cols-4'
// The first row on the widest screen is above the fold (frontend design 9).
const FIRST_ROW = 4

export function ShowCards({ shows }: { shows: BrowseCard[] }) {
  return (
    <ul className={grid}>
      {shows.map((show, index) => (
        <li key={show.id} className="relative flex min-w-0 flex-col gap-sm wrap-break-word">
          <div className="relative">
            {/* No alt text: the card says the Show's name already (frontend design 9). */}
            <Poster key={show.posterUrl} url={show.posterUrl} alt="" eager={index < FIRST_ROW} />
            <DateTab dateTime={show.startsAt} className="absolute top-0 left-0">
              {formatShowDay(show.startsAt)}
            </DateTab>
          </div>
          <h2 className="type-headline-md">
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
          <p className="type-label-sm">{formatShowTime(show.startsAt)}</p>
          <p className="type-label-sm text-muted-foreground">
            {show.venue.name}, {show.venue.city}
          </p>
        </li>
      ))}
    </ul>
  )
}

// The list's own shape: a Poster box and two lines of text for each card.
export function ShowCardsSkeleton() {
  return (
    <ul aria-hidden="true" className={grid}>
      {[0, 1, 2, 3].map((slot) => (
        <li key={slot} className="flex flex-col gap-sm">
          <Skeleton className="aspect-3/4" />
          <Skeleton className="h-8" />
          <Skeleton className="h-4 w-2/3" />
        </li>
      ))}
    </ul>
  )
}
