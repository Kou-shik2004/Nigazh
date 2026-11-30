import { cn } from 'cn'

import { strings } from '@/strings'

// What is left of the Reservation (frontend design 6): a warning style under a minute, and a screen reader hears it
// at one minute and at the end only, never every second.
export function Timer({ seconds }: { seconds: number }) {
  const clock = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
  let news = ''
  if (seconds === 0) news = strings.checkout.timeUp
  else if (seconds <= 60) news = strings.checkout.oneMinute
  return (
    <div className="flex flex-col gap-xs rounded-md bg-surface-raised p-lg text-center">
      <p className={cn('type-headline-sm', seconds < 60 && 'text-destructive')}>
        {strings.checkout.timeLeft(clock)}
      </p>
      <output className="sr-only">{news}</output>
    </div>
  )
}
