import { ArmchairIcon } from '@phosphor-icons/react/dist/csr/Armchair'
import { CalendarPlusIcon } from '@phosphor-icons/react/dist/csr/CalendarPlus'
import { ChartBarIcon } from '@phosphor-icons/react/dist/csr/ChartBar'
import { UsersIcon } from '@phosphor-icons/react/dist/csr/Users'
import { useSuspenseQuery } from '@tanstack/react-query'
import { createFileRoute, Link } from '@tanstack/react-router'

import type { MeResponse } from '@/client/types.gen'
import { SeatRows } from '@/components/seat-rows'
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
  const text = strings.organizerApply
  return (
    <section
      aria-labelledby="apply-heading"
      className="stage-glow -mt-xl grid items-start gap-2xl pt-2xl lg:grid-cols-2 lg:gap-x-3xl"
    >
      <ApplyIntro />
      <div className="flex flex-col gap-lg rounded-lg border border-border bg-surface p-lg lg:p-xl">
        <h2 className="type-headline-sm">{text.formTitle}</h2>
        <ApplyState role={me.role} status={me.organizerProfileStatus} />
      </div>
    </section>
  )
}

// What an organizer gets and what happens after sending, for someone who has not decided yet.
function ApplyIntro() {
  const text = strings.organizerApply
  const benefits = [
    [CalendarPlusIcon, text.benefits.list],
    [ArmchairIcon, text.benefits.seats],
    [ChartBarIcon, text.benefits.sales],
    [UsersIcon, text.benefits.people],
  ] as const
  return (
    <div className="flex flex-col gap-xl">
      <h1 id="apply-heading" className="type-headline-lg lg:type-display-sm">
        {text.heading}
      </h1>
      <section className="flex flex-col gap-md">
        <h2 className="type-headline-sm">{text.can}</h2>
        <ul className="flex flex-col gap-md">
          {benefits.map(([Icon, benefit]) => (
            <li key={benefit} className="flex items-start gap-md">
              <Icon className="mt-0.5 size-5 shrink-0 text-primary" aria-hidden="true" />
              <span>{benefit}</span>
            </li>
          ))}
        </ul>
      </section>
      <section className="flex flex-col gap-md">
        <h2 className="type-headline-sm">{text.next}</h2>
        <ol className="flex list-decimal flex-col gap-sm pl-xl">
          {text.steps.map((step) => (
            <li key={step}>{step}</li>
          ))}
        </ol>
      </section>
      <SeatRows />
    </div>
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
