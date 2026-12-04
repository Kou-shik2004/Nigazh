import { useMutation, useQuery } from '@tanstack/react-query'
import { useState } from 'react'

import { accountsRequestDeletionMutation } from '@/client/@tanstack/react-query.gen'
import { ConfirmDialog } from '@/components/confirm-dialog'
import { ApiError, type ErrorCode, errorText } from '@/lib/errors'
import { meOptions } from '@/lib/me'
import { showFullPage } from '@/lib/page-state'
import { strings } from '@/strings'

const text = strings.deleteAccount

// The refusals said inside the dialog; any other failure is the global handler's (frontend design 3).
const refusals: ErrorCode[] = ['DEMO_ACCOUNT_LOCKED', 'RATE_LIMITED']

// A Buyer or an Organizer deletes their own account (V1.1 03). The Admin has no such section: the site has one Admin, and
// the API refuses it too. Once asked, every page shows that the account is being deleted until Clerk signs it out.
export function DeleteAccount() {
  const { data: me } = useQuery(meOptions())
  const [open, setOpen] = useState(false)
  const remove = useMutation({
    ...accountsRequestDeletionMutation(),
    meta: { handledCodes: refusals },
    onSuccess: () => {
      setOpen(false)
      showFullPage({ kind: 'beingDeleted' })
    },
  })
  const failure = remove.error
  const refused = failure instanceof ApiError && refusals.some((code) => code === failure.code)

  if (me?.role !== 'buyer' && me?.role !== 'organizer') return null
  return (
    <section
      aria-labelledby="delete-account-heading"
      className="flex w-full max-w-prose flex-col gap-md rounded-lg border border-border p-xl"
    >
      <h2 id="delete-account-heading" className="type-headline-sm">
        {text.heading}
      </h2>
      <ul className="flex list-disc flex-col gap-xs pl-lg type-body-md">
        <li>{text.erased}</li>
        <li>{text.kept}</li>
        <li>{text.takesTime}</li>
      </ul>
      <div>
        <ConfirmDialog
          trigger={text.action}
          title={text.title}
          consequence={text.consequence}
          confirm={text.confirm}
          keep={text.keep}
          open={open}
          pending={remove.isPending}
          error={refused ? errorText(failure) : null}
          onOpenChange={(next) => {
            setOpen(next)
            if (!next) remove.reset()
          }}
          onConfirm={() => remove.mutate({})}
        />
      </div>
    </section>
  )
}
