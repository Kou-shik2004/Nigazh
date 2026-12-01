import { Skeleton } from '@/components/ui/skeleton'

// In its own file: a route's loading state is part of the first download, the page it stands for is not.
// The page's own shape: the header with a Poster box, then lines.
export function ShowPageSkeleton() {
  return (
    <div aria-busy="true" className="flex flex-col gap-2xl">
      <div className="flex flex-col items-center gap-xl lg:flex-row lg:items-end">
        <div className="w-48 lg:w-64">
          <Skeleton className="aspect-3/4" />
        </div>
        <Skeleton className="h-14 w-2/3" />
      </div>
      <div className="flex flex-col gap-md">
        <Skeleton className="h-4 w-2/3" />
        <Skeleton className="h-11 w-1/2" />
      </div>
    </div>
  )
}
