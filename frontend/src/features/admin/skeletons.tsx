import { Skeleton } from '@/components/ui/skeleton'

// Their own file: the router does not split a route's `pendingComponent` from the first page.
export function TableSkeleton() {
  return (
    <div aria-busy="true" className="flex flex-col gap-md">
      <Skeleton className="h-4 w-1/2" />
      <Skeleton className="h-11" />
      <Skeleton className="h-11" />
      <Skeleton className="h-11" />
    </div>
  )
}
