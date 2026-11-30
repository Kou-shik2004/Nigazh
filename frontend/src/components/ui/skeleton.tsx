import { cn } from 'cn'

// A placeholder for content that is on its way. It pulses, so a wait looks alive; reduced motion stops it (app.css).
function Skeleton({ className, ...props }: React.ComponentProps<'div'>) {
  return (
    <div
      data-slot="skeleton"
      aria-hidden="true"
      className={cn('animate-pulse rounded-md bg-surface-raised', className)}
      {...props}
    />
  )
}

export { Skeleton }
