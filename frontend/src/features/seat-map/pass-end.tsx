import { useNavigate } from '@tanstack/react-router'
import { useEffect } from 'react'

import { removePass } from '@/lib/queue-pass'
import { useSecondsLeft } from '@/lib/use-countdown'

// A pass that ends with no Reservation sends the Buyer back to the queue page (frontend design 6, timers).
export function PassEnd({ showId, endsAt }: { showId: string; endsAt: number }) {
  const seconds = useSecondsLeft(endsAt)
  const navigate = useNavigate()
  useEffect(() => {
    if (seconds > 0) return
    removePass(showId)
    void navigate({
      to: '/shows/$showId/queue',
      params: { showId },
      search: { turnEnded: true },
      replace: true,
    })
  }, [seconds, showId, navigate])
  return null
}
