import type { AdminShow } from '@/client/types.gen'
import { Button } from '@/components/ui/button'
import { formatShowTime } from '@/lib/format'
import { strings } from '@/strings'

import { HistoryLink } from './history-link'
import { AdminCancel, QueueSwitch } from './show-actions'

const text = strings.admin.shows
const labels = strings.organizerShows

export function ShowDetails({ show, etag }: { show: AdminShow; etag: string }) {
  const facts = [
    [labels.status, labels.statuses[show.status]],
    [labels.when, formatShowTime(show.startsAt)],
    [labels.bookingOpens, formatShowTime(show.bookingOpensAt)],
    [labels.bookingCloses, formatShowTime(show.bookingClosesAt)],
    [text.organizer, show.organizerDeleted ? text.organizerDeleted : text.organizerActive],
  ]
  return (
    <div className="mx-auto flex w-full max-w-prose flex-col items-start gap-lg">
      <h1 className="type-headline-lg">{show.name}</h1>
      <p className="type-body-md text-muted-foreground">{show.performer}</p>
      <dl className="grid w-full grid-cols-2 gap-x-xl gap-y-sm rounded-lg border border-border bg-surface p-lg">
        {facts.map(([label, value]) => (
          <div key={label} className="contents">
            <dt className="type-label-sm text-muted-foreground">{label}</dt>
            <dd className="type-body-md">{value}</dd>
          </div>
        ))}
      </dl>
      <QueueSwitch show={show} etag={etag} />
      <HistoryLink targetType="show" targetId={show.id} />
      {!show.organizerDeleted && (
        // Disabled with the reason, never hidden (standard 11).
        <div className="flex flex-col items-start gap-xs">
          <Button variant="secondary" disabled focusableWhenDisabled aria-describedby="edit-reason">
            {text.edit}
          </Button>
          <p id="edit-reason" className="type-body-sm text-muted-foreground">
            {text.editOnlyWhen}
          </p>
        </div>
      )}
      {/* The action that cannot be undone comes last, apart from the others. */}
      <div className="flex w-full justify-end border-t border-border pt-lg">
        <AdminCancel show={show} />
      </div>
    </div>
  )
}
