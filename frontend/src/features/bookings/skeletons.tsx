import { Skeleton } from '@/components/ui/skeleton'

// Their own file: the router does not split a route's `pendingComponent` from the first page.
export function BookingSkeleton() {
  return (
    <div aria-busy="true" className="mx-auto flex w-full max-w-prose flex-col gap-md">
      <Skeleton className="h-14 w-2/3" />
      <Skeleton className="h-4 w-1/3" />
      <Skeleton className="h-24" />
      <Skeleton className="h-24" />
    </div>
  )
}
