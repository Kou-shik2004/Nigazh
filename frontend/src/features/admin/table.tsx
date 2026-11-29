import { Empty, EmptyHeader, EmptyTitle } from '@/components/ui/empty'

// The Admin's tables share one shape: a header line and one row each.
export function Table({ headings, children }: { headings: string[]; children: React.ReactNode }) {
  return (
    <table className="w-full table-fixed text-left wrap-break-word">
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
  )
}

export function Nothing({ title }: { title: string }) {
  return (
    <Empty>
      <EmptyHeader>
        <EmptyTitle level={2}>{title}</EmptyTitle>
      </EmptyHeader>
    </Empty>
  )
}
