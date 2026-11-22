import { ClockIcon } from '@phosphor-icons/react/dist/csr/Clock'
import { LockIcon } from '@phosphor-icons/react/dist/csr/Lock'
import { PlugsConnectedIcon } from '@phosphor-icons/react/dist/csr/PlugsConnected'
import { useEffect } from 'react'

import { Empty, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from '@/components/ui/empty'
import type { FullPageFailure } from '@/lib/failure'
import { strings } from '@/strings'

// The states that replace the whole page, whatever page it was (frontend design 2): the site is paused for a moment,
// sign-in cannot be reached, or the account is suspended. The first two try again by themselves after the seconds the
// API named (3.13). A suspended account stays as it is and is never signed out (E3).
export function FullPageState({
  failure,
  onReload,
}: {
  failure: FullPageFailure
  onReload: () => void
}) {
  const retryAfter = failure.kind === 'suspended' ? null : failure.retryAfter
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
        </EmptyMedia>
        <EmptyTitle level={1}>{text.title}</EmptyTitle>
        <EmptyDescription>
          {text.body}
          {failure.kind === 'suspended' && (
            <>
              {' '}
              <a
                href={`mailto:${strings.contactEmail}`}
                className="text-primary underline underline-offset-4"
              >
                {strings.contactEmail}
              </a>
            </>
          )}
        </EmptyDescription>
      </EmptyHeader>
    </Empty>
  )
}
