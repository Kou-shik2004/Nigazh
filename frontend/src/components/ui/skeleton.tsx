import { cn } from 'cn'

// A placeholder for content that is on its way. It does not pulse: nothing animates by itself (DESIGN.md, Motion).
function Skeleton({ className, ...props }: React.ComponentProps<'div'>) {
  return (
    <div
      data-slot="skeleton"
      aria-hidden="true"
      className={cn('rounded-sm bg-surface-raised', className)}
      {...props}
    />
  )
}

export { Skeleton }
