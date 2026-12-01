import { useSuspenseQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { useId } from 'react'

import type { ShowDetail } from '@/client/types.gen'
import { Button, buttonVariants } from '@/components/ui/button'
import { formatShowTime, formatTimeLeft } from '@/lib/format'
import { mainAction, type MainAction } from '@/lib/main-action'
import { meOptions } from '@/lib/me'
import { useServerNow } from '@/lib/use-countdown'
import { strings } from '@/strings'

function label(action: Exclude<MainAction, { kind: 'cancelled' }>): string {
  switch (action.kind) {
    case 'opensLater':
      return strings.showPage.opens(formatShowTime(new Date(action.until).toISOString()))
    case 'queueOpensLater':
      return strings.showPage.queueOpens(formatShowTime(new Date(action.until).toISOString()))
    case 'joinQueue':
      return strings.showPage.joinQueue
    case 'pickSeats':
      return strings.showPage.pickSeats
    case 'closed':
      return strings.showPage.closed
  }
}

export function BookingAction({ show }: { show: ShowDetail }) {
  const { data: me } = useSuspenseQuery(meOptions())
  const now = useServerNow()
  const reasonId = useId()
  const action = mainAction(show, now)
  if (action.kind === 'cancelled') {
    return <p>{strings.showPage.cancelled}</p>
  }
  // Disabled with the reason, never hidden (standard 11, F39): only a Buyer books (3.23).
  const buyer = me.role === 'buyer'
  const waiting = action.kind !== 'joinQueue' && action.kind !== 'pickSeats'
  return (
    <div className="flex flex-col items-stretch gap-sm">
      {action.kind === 'pickSeats' && buyer ? (
        <Link
          to="/shows/$showId/seats"
          params={{ showId: show.id }}
          className={buttonVariants({ size: 'lg' })}
        >
          {label(action)}
        </Link>
      ) : action.kind === 'joinQueue' && buyer ? (
        <Link
          to="/shows/$showId/queue"
          params={{ showId: show.id }}
          className={buttonVariants({ size: 'lg' })}
        >
          {label(action)}
        </Link>
      ) : (
        <Button
          size="sentence"
          disabled={waiting || !buyer}
          focusableWhenDisabled={!buyer}
          aria-describedby={buyer ? undefined : reasonId}
        >
          {label(action)}
        </Button>
      )}
      {!buyer && (
        <p id={reasonId} className="type-body-sm text-muted-foreground">
          {strings.showPage.buyerOnly}
        </p>
      )}
      {'until' in action && (
        <p className="type-label-md">
          {strings.showPage.timeLeft}{' '}
          <span role="timer">
            {formatTimeLeft(Math.max(0, Math.ceil((action.until - now) / 1000)))}
          </span>
        </p>
      )}
    </div>
  )
}
