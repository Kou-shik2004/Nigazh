import { TrayIcon } from '@phosphor-icons/react/dist/csr/Tray'

import { Empty, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from '@/components/ui/empty'
import { strings } from '@/strings'

// The Admin's tables share one shape: a header line and one row each.
export function Table({ headings, children }: { headings: string[]; children: React.ReactNode }) {
  return (
    <div className="w-full overflow-x-auto rounded-lg border border-border bg-surface px-lg py-sm">
      <table className="w-full min-w-160 table-fixed text-left wrap-break-word">
        <thead className="type-label-sm text-muted-foreground">
          <tr>
            {headings.map((heading) => (
              <th key={heading} scope="col" className="py-xs pr-sm">
                {heading}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="type-body-sm">{children}</tbody>
      </table>
    </div>
  )
}

// An empty list says what will show up in it.
export function Nothing({ title }: { title: string }) {
  return (
    <Empty>
      <EmptyHeader>
        <EmptyMedia>
          <TrayIcon />
        </EmptyMedia>
        <EmptyTitle level={2}>{title}</EmptyTitle>
        <EmptyDescription>{strings.admin.emptyText}</EmptyDescription>
      </EmptyHeader>
    </Empty>
  )
}
