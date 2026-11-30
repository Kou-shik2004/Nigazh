import { useSuspenseQuery } from '@tanstack/react-query'
import { createFileRoute, Link } from '@tanstack/react-router'

import type { MeResponse } from '@/client/types.gen'
import { buttonVariants } from '@/components/ui/button'
import { ApplyForm } from '@/features/organizer-profile/apply-form'
import { Rejected } from '@/features/organizer-profile/rejected'
import { meOptions } from '@/lib/me'
import { pageHead } from '@/lib/page-head'
import { strings } from '@/strings'

// Outside the Organizer guard: a new Organizer is still a Buyer until this form is sent (3.22). The API decides who may
// send it.
export const Route = createFileRoute('/_authed/organizer/apply')({
  head: () => pageHead(strings.pages.organizerApply),
  component: ApplyPage,
})

function ApplyPage() {
  const { data: me } = useSuspenseQuery(meOptions())
  return (
    <section
      aria-labelledby="apply-heading"
      className="mx-auto flex w-full max-w-prose flex-col gap-xl"
    >
      <h1 id="apply-heading" className="type-headline-lg">
        {strings.pages.organizerApply}
      </h1>
      <div className="flex flex-col gap-lg rounded-lg border border-border bg-surface p-lg">
        <ApplyState role={me.role} status={me.organizerProfileStatus} />
      </div>
    </section>
  )
}

function ApplyState({
  role,
  status,
}: {
  role: MeResponse['role']
  status: MeResponse['organizerProfileStatus']
}) {
  const text = strings.organizerApply
  if (role === 'admin') return <p className="type-body-md">{text.admin}</p>
  if (status === 'pending') {
    return (
      <div className="flex flex-col gap-md">
        <p className="type-headline-sm">{text.pendingTitle}</p>
        <p className="type-body-md">{text.pendingText}</p>
      </div>
    )
  }
  if (status === 'rejected') return <Rejected />
  if (status === 'approved') {
    return (
      <div className="flex flex-col items-start gap-md">
        <p className="type-headline-sm">{text.approvedTitle}</p>
        <Link to="/organizer/shows" className={buttonVariants()}>
          {text.approvedAction}
        </Link>
      </div>
    )
  }
  return (
    <>
      <p className="type-body-md">{text.intro}</p>
      <ApplyForm />
    </>
  )
}
