import { useQuery, useQueryClient, useSuspenseQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { useId } from 'react'

import type { ShowDetail } from '@/client/types.gen'
import { Button, buttonVariants } from '@/components/ui/button'
import { formatShowTime, formatTimeLeft } from '@/lib/format'
import { mainAction } from '@/lib/main-action'
import { meOptions } from '@/lib/me'
import { useServerNow } from '@/lib/use-countdown'
import { strings } from '@/strings'

import { JoinForm } from './join-form'
import { queueStateOptions } from './queries'

const text = strings.queue
const numbers = new Intl.NumberFormat('en-IN')

// The join, shown but not usable, with why (standard 11, F39).
function JoinDisabled({ label, reason }: { label: string; reason?: string }) {
  const reasonId = useId()
  return (
    <div className="flex flex-col items-start gap-sm">
      <Button disabled focusableWhenDisabled aria-describedby={reason ? reasonId : undefined}>
        {label}
      </Button>
      {reason && (
        <p id={reasonId} className="type-body-sm text-muted-foreground">
          {reason}
        </p>
      )}
    </div>
  )
}

function Waiting({ showId }: { showId: string }) {
  const queryClient = useQueryClient()
  const { data } = useQuery(queueStateOptions(showId))
  if (!data || data.place === null) {
    return (
      <JoinForm
        showId={showId}
        onJoined={({ place }) =>
          queryClient.setQueryData(queueStateOptions(showId).queryKey, { place, paused: false })
        }
      />
    )
  }
  return (
    <output className="block type-headline-md">{text.place(numbers.format(data.place))}</output>
  )
}

function Phase({ show }: { show: ShowDetail }) {
  const { data: me } = useSuspenseQuery(meOptions())
  const now = useServerNow()
  const action = mainAction(show, now)
  const opens = Date.parse(show.bookingOpensAt)
  if (action.kind === 'cancelled') return <p>{strings.showPage.cancelled}</p>
  if (action.kind === 'closed') return <p>{strings.showPage.closed}</p>
  if (!show.queueEnabled) return <p>{strings.errorTexts.QUEUE_NOT_ENABLED}</p>
  return (
    <>
      {now < opens && (
        <p className="type-label-md">
          {text.opensIn} <span role="timer">{formatTimeLeft(Math.ceil((opens - now) / 1000))}</span>
        </p>
      )}
      {me.role !== 'buyer' ? (
        <JoinDisabled label={strings.showPage.joinQueue} reason={strings.showPage.buyerOnly} />
      ) : action.kind === 'queueOpensLater' ? (
        <JoinDisabled
          label={strings.showPage.joinQueue}
          reason={strings.showPage.queueOpens(formatShowTime(new Date(action.until).toISOString()))}
        />
      ) : (
        <Waiting showId={show.id} />
      )}
    </>
  )
}

// The queue of one Show (3.8; frontend design 6, "The queue page").
export function QueuePage({ show }: { show: ShowDetail }) {
  return (
    <div className="flex max-w-prose flex-col items-start gap-lg wrap-break-word">
      <header className="flex flex-col items-start gap-xs">
        <h1 className="type-headline-md">{text.heading}</h1>
        <p className="type-body-md">{show.name}</p>
        <Link
          to="/shows/$showId"
          params={{ showId: show.id }}
          className={buttonVariants({ variant: 'link' })}
        >
          {strings.seatMap.back}
        </Link>
      </header>
      <Phase show={show} />
    </div>
  )
}
