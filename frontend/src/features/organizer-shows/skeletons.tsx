import { Skeleton } from '@/components/ui/skeleton'

// Their own file: the router does not split a route's `pendingComponent` from the first page, so a skeleton beside its
// page would carry the whole page (the cancel dialog with it) into the first download.

// The table's own shape: a header line and rows.
export function ShowsTableSkeleton() {
  return (
    <div aria-busy="true" className="flex flex-col gap-md">
      <Skeleton className="h-4 w-1/2" />
      <Skeleton className="h-11" />
      <Skeleton className="h-11" />
      <Skeleton className="h-11" />
    </div>
  )
}

export function OverviewSkeleton() {
  return (
    <div aria-busy="true" className="flex flex-col gap-md">
      <Skeleton className="h-14 w-2/3" />
      <Skeleton className="h-11 w-1/2" />
      <Skeleton className="h-4 w-1/3" />
      <Skeleton className="h-4 w-1/3" />
    </div>
  )
}

export function ShowFormSkeleton() {
  return (
    <div aria-busy="true" className="flex max-w-prose flex-col gap-md">
      <Skeleton className="h-14 w-2/3" />
      <Skeleton className="h-11" />
      <Skeleton className="h-11" />
      <Skeleton className="h-11" />
      <Skeleton className="h-32" />
    </div>
  )
}

export function BuyersSkeleton() {
  return (
    <div aria-busy="true" className="flex flex-col gap-md">
      <Skeleton className="h-11 w-1/3" />
      <Skeleton className="h-11" />
      <Skeleton className="h-11" />
      <Skeleton className="h-11" />
    </div>
  )
}
