import { useBlocker } from '@tanstack/react-router'

import { ConfirmDialog } from '@/components/confirm-dialog'
import { strings } from '@/strings'

// A form with unsent changes asks before it is left, in the app and when the tab is closed (frontend design 4, Forms;
// standard 11, Interaction rules). An ended session still goes to sign-in: nothing could be sent from here any more.
export function LeaveGuard({ when }: { when: boolean }) {
  const blocker = useBlocker({
    shouldBlockFn: ({ next }) => when && next.pathname !== '/sign-in',
    enableBeforeUnload: () => when,
    withResolver: true,
  })
  const text = strings.leaveForm
  return (
    <ConfirmDialog
      title={text.title}
      consequence={text.consequence}
      confirm={text.confirm}
      keep={text.stay}
      open={blocker.status === 'blocked'}
      pending={false}
      error={null}
      onOpenChange={(open) => {
        if (!open) blocker.reset?.()
      }}
      onConfirm={() => blocker.proceed?.()}
    />
  )
}
