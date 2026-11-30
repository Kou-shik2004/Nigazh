import { useQuery } from '@tanstack/react-query'

import { Poster } from '@/components/poster'
import { showOptions } from '@/lib/show-query'

// The Poster of a Booking's Show. A Booking does not carry it, so it is read from the Show (cached); a ticket without
// it is still a ticket, so a failure shows the placeholder.
function ShowPoster({ showId }: { showId: string }) {
  const { data } = useQuery({ ...showOptions(showId), throwOnError: false })
  const url = data?.poster?.small ?? null
  return <Poster key={url} url={url} alt="" />
}

// A ticket: the Poster, the facts, and a stub past a perforated edge with two notches. On a phone the stub is below.
export function TicketFrame({
  showId,
  stub,
  children,
}: {
  showId: string
  stub: React.ReactNode
  children: React.ReactNode
}) {
  return (
    <div className="flex flex-col overflow-hidden rounded-lg border border-border bg-surface lg:flex-row">
      <div className="flex min-w-0 flex-1 items-center gap-lg p-lg">
        <div className="w-24 shrink-0">
          <ShowPoster showId={showId} />
        </div>
        <div className="flex min-w-0 flex-col gap-xs wrap-break-word">{children}</div>
      </div>
      <div className="relative flex flex-col items-start justify-center gap-xs border-t-2 border-dashed border-border p-lg lg:w-48 lg:border-t-0 lg:border-l-2">
        <span
          aria-hidden="true"
          className="absolute -top-2.5 -left-2.5 size-5 rounded-full border border-border bg-background"
        />
        <span
          aria-hidden="true"
          className="absolute -top-2.5 -right-2.5 size-5 rounded-full border border-border bg-background lg:top-auto lg:right-auto lg:-bottom-2.5 lg:-left-2.5"
        />
        {stub}
      </div>
    </div>
  )
}
