import { cva, type VariantProps } from 'class-variance-authority'
import { cn } from 'cn'

// What a page shows when it has nothing to show: an empty list, a missing page, a full-page state.
function Empty({ className, ...props }: React.ComponentProps<'div'>) {
  return (
    <div
      data-slot="empty"
      className={cn(
        'flex w-full flex-col items-center justify-center gap-lg rounded-lg border border-border bg-surface p-2xl text-center text-balance',
        className,
      )}
      {...props}
    />
  )
}

function EmptyHeader({ className, ...props }: React.ComponentProps<'div'>) {
  return (
    <div
      data-slot="empty-header"
      className={cn('flex flex-col items-center gap-sm', className)}
      {...props}
    />
  )
}

// The icon sits on a raised disc; `error` colours it with the status colour (an error is the only use of it).
const emptyMediaVariants = cva(
  'flex size-11 shrink-0 items-center justify-center rounded-full bg-surface-raised [&_svg]:size-5',
  {
    variants: {
      variant: {
        default: 'text-foreground',
        error: 'text-destructive',
      },
    },
    defaultVariants: { variant: 'default' },
  },
)

function EmptyMedia({
  className,
  variant,
  ...props
}: React.ComponentProps<'div'> & VariantProps<typeof emptyMediaVariants>) {
  return (
    <div
      data-slot="empty-media"
      aria-hidden="true"
      className={cn(emptyMediaVariants({ variant, className }))}
      {...props}
    />
  )
}

// An `h2` unless the page says otherwise: a full-page state passes `level={1}`.
function EmptyTitle({
  className,
  level = 2,
  children,
  ...props
}: React.ComponentProps<'h2'> & { level?: 1 | 2 | 3 | 4 | 5 | 6 }) {
  const Heading = `h${level}` as const
  return (
    <Heading data-slot="empty-title" className={cn('type-headline-md', className)} {...props}>
      {children}
    </Heading>
  )
}

function EmptyDescription({ className, ...props }: React.ComponentProps<'p'>) {
  return (
    <p
      data-slot="empty-description"
      className={cn('type-body-sm text-muted-foreground', className)}
      {...props}
    />
  )
}

function EmptyContent({ className, ...props }: React.ComponentProps<'div'>) {
  return (
    <div
      data-slot="empty-content"
      className={cn('flex flex-wrap justify-center gap-sm', className)}
      {...props}
    />
  )
}

export { Empty, EmptyHeader, EmptyMedia, EmptyTitle, EmptyDescription, EmptyContent }
