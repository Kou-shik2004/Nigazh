import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'

import { serverClockOffset } from '@/lib/api'
import { parsePass, readPass, savePass } from '@/lib/queue-pass'
import { showOptions } from '@/lib/show-query'

// The queue pass as the seat map knows it: the one stored for this Show, or one that arrives on its stream when the
// Admin turns the queue on during a sale (3.10). The Buyer stays on the map.
export function usePass(showId: string) {
  const queryClient = useQueryClient()
  const [endsAt, setEndsAt] = useState(
    () => readPass(showId, Date.now() + serverClockOffset())?.passEndsAt ?? null,
  )
  const [letIn, setLetIn] = useState(false)
  const receive = (data: string) => {
    const pass = parsePass(data)
    if (pass.passEndsAt <= Date.now() + serverClockOffset()) return
    savePass(showId, pass)
    setEndsAt(pass.passEndsAt)
    setLetIn(true)
    // The Show is queued now: the pages after this one must know.
    void queryClient.invalidateQueries({ queryKey: showOptions(showId).queryKey })
  }
  return { endsAt, letIn, receive }
}
