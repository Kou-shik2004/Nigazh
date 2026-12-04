import { ClockIcon } from '@phosphor-icons/react/dist/csr/Clock'
import { HourglassIcon } from '@phosphor-icons/react/dist/csr/Hourglass'
import { LockIcon } from '@phosphor-icons/react/dist/csr/Lock'
import { PlugsConnectedIcon } from '@phosphor-icons/react/dist/csr/PlugsConnected'
import { useEffect } from 'react'

import { Empty, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from '@/components/ui/empty'
import type { FullPageFailure } from '@/lib/failure'
import { strings } from '@/strings'

// The states that replace the whole page, whatever page it was (frontend design 2): the site is paused for a moment,
// sign-in cannot be reached, the account is suspended, or it is being deleted. The first two try again by themselves after
// the seconds the API named (3.13). A suspended account stays as it is and is never signed out (E3); one being deleted
// stays until Clerk ends its session when the erase is done (V1.1 03).
export function FullPageState({
  failure,
  onReload,
}: {
  failure: FullPageFailure
  onReload: () => void
}) {
  // Only the two passing states carry a wait; a suspended account and one being deleted stay as they are.
  const retryAfter = 'retryAfter' in failure ? failure.retryAfter : null
  // A timer is a system outside React. It starts again for a new wait and is gone with the page.
  useEffect(() => {
    if (retryAfter === null) return
    const timer = setTimeout(onReload, retryAfter * 1000)
    return () => clearTimeout(timer)
  }, [retryAfter, onReload])

  const text = strings.failures[failure.kind]
  return (
    <Empty role="alert">
      <EmptyHeader>
        <EmptyMedia variant="error">
          {failure.kind === 'backSoon' && <ClockIcon />}
          {failure.kind === 'signInUnavailable' && <PlugsConnectedIcon />}
          {failure.kind === 'suspended' && <LockIcon />}
          {failure.kind === 'beingDeleted' && <HourglassIcon />}
        </EmptyMedia>
        <EmptyTitle level={1}>{text.title}</EmptyTitle>
        <EmptyDescription>{text.body}</EmptyDescription>
      </EmptyHeader>
    </Empty>
  )
}
