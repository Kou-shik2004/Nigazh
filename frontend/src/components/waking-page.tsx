import { useQuery } from '@tanstack/react-query'
import { useEffect, useState, useSyncExternalStore } from 'react'

import architecture from '@/assets/waking/architecture.webp'
import queue from '@/assets/waking/queue.webp'
import seatMap from '@/assets/waking/seat-map.webp'
import ticket from '@/assets/waking/ticket.webp'
import { systemWakeDatabaseOptions } from '@/client/@tanstack/react-query.gen'
import type { WakeInfo } from '@/client/types.gen'
import { Button, buttonVariants } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'
import { ApiError } from '@/lib/errors'
import { strings } from '@/strings'

// The repository the README and the code live in (public at launch). Its links open a new tab, so this page keeps
// checking and opens the asked-for page meanwhile.
const REPOSITORY = 'https://github.com/Kou-shik2004/Nigazh'

// After this long the page stops checking and says so (ticket 02 of the sleeping database): the longest measured wait,
// a stop and then a start, is about 9 minutes.
const TAKING_LONGER_SECONDS = 600

// Taken on the live site as the demo Buyer (14 Dec), each cut to 16:10; the ticket is page 1 of its PDF.
const screenshots = [
  { src: queue, width: 656, height: 410, text: strings.failures.waking.screenshots.queue },
  { src: seatMap, width: 880, height: 550, text: strings.failures.waking.screenshots.seatMap },
  { src: ticket, width: 1280, height: 800, text: strings.failures.waking.screenshots.ticket },
]

// Read four times a second, so the waited time is at most a quarter of a second late; React draws again only when the
// whole second changes.
function everyTick(notify: () => void) {
  const timer = setInterval(notify, 250)
  return () => clearInterval(timer)
}

function useSecondsSince(since: number): number {
  return useSyncExternalStore(everyTick, () => Math.floor((Date.now() - since) / 1000))
}

function clock(seconds: number): string {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
}

// The page a visit sees while the database it woke starts (3.13, the sleeping database): the usual wait, the time already
// waited, and something worth looking at. It asks `GET /wake` every `retryAfter` seconds, which also sends the start again
// when the last one could not be made (a stop had to end first); when the database answers it reloads the same address,
// so a deep link and the Clerk session are kept.
export function WakingPage({
  retryAfter,
  wake,
  onReload,
}: {
  retryAfter: number
  wake: WakeInfo | null
  onReload: () => void
}) {
  const text = strings.failures.waking
  const [since] = useState(Date.now)
  const waited = useSecondsSince(since)
  const slow = waited >= TAKING_LONGER_SECONDS
  const check = useQuery({
    ...systemWakeDatabaseOptions(),
    // Each check is a new question: nothing is kept, and a failed one is asked again at the next interval, also while
    // the visitor reads another tab (the start after a stop is sent by a check).
    staleTime: 0,
    gcTime: 0,
    retry: false,
    refetchInterval: slow ? false : retryAfter * 1000,
    refetchIntervalInBackground: true,
  })
  const ready = check.isSuccess
  // A reload is outside React: the whole app starts again on the address that was asked for.
  useEffect(() => {
    if (ready) onReload()
  }, [ready, onReload])

  // The newest answer says where the wake is now (a stop that ended is now a start).
  const latest =
    check.error instanceof ApiError && check.error.code === 'WAKING_UP' ? check.error.wake : null
  const current = latest ?? wake
  const minutes = current === null ? null : Math.max(1, Math.round(current.expectedSeconds / 60))
  const estimate =
    minutes === null
      ? null
      : current?.state === 'going_to_sleep'
        ? text.goingToSleep(minutes)
        : text.usual(minutes)

  return (
    <div className="flex flex-col gap-2xl">
      <section className="flex max-w-prose flex-col gap-md">
        <h1 className="type-display-sm">{slow ? text.slowTitle : text.title}</h1>
        <p className="type-body-md text-muted-foreground">{slow ? text.slowBody : text.why}</p>
        {!slow && estimate !== null && <p className="type-body-md">{estimate}</p>}
        <div className="flex items-center gap-sm type-label-lg">
          {!slow && <Spinner className="size-5" />}
          <span>
            {text.waited} <time dateTime={`PT${waited}S`}>{clock(waited)}</time>
          </span>
        </div>
        {/* Said politely, and only when it changes: never the ticking time. */}
        <output className="sr-only">
          {ready ? text.ready : slow ? text.slowTitle : text.status}
        </output>
        {slow && (
          <div>
            <Button onClick={onReload}>{text.tryAgain}</Button>
          </div>
        )}
      </section>

      <Meanwhile />
    </div>
  )
}

// Something worth looking at while the database wakes: how the site is built and what it does.
function Meanwhile() {
  const text = strings.failures.waking
  return (
    <section aria-labelledby="waking-meanwhile" className="flex flex-col gap-lg">
      <h2 id="waking-meanwhile" className="type-headline-md">
        {text.meanwhile}
      </h2>
      <figure className="flex flex-col gap-sm">
        {/* The diagram is wide: on a phone, a tap opens it whole, to zoom. */}
        <a href={architecture} target="_blank" rel="noreferrer">
          <img
            src={architecture}
            alt={text.diagram.alt}
            width={1610}
            height={761}
            className="h-auto w-full rounded-md border border-border"
          />
        </a>
        <figcaption className="type-body-sm text-muted-foreground">
          {text.diagram.caption}
        </figcaption>
      </figure>
      <ul className="grid gap-lg md:grid-cols-3">
        {screenshots.map((shot) => (
          <li key={shot.src}>
            <figure className="flex flex-col gap-sm">
              <img
                src={shot.src}
                alt={shot.text.alt}
                width={shot.width}
                height={shot.height}
                loading="lazy"
                className="h-auto w-full rounded-md border border-border"
              />
              <figcaption className="type-body-sm text-muted-foreground">
                {shot.text.caption}
              </figcaption>
            </figure>
          </li>
        ))}
      </ul>
      <div className="flex flex-wrap gap-md">
        <a
          href={`${REPOSITORY}#readme`}
          target="_blank"
          rel="noreferrer"
          className={buttonVariants({ variant: 'secondary' })}
        >
          {text.readme}
        </a>
        <a
          href={REPOSITORY}
          target="_blank"
          rel="noreferrer"
          className={buttonVariants({ variant: 'secondary' })}
        >
          {text.code}
        </a>
      </div>
    </section>
  )
}
