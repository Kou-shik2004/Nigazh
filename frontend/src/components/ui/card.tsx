import { cva, type VariantProps } from 'class-variance-authority'
import { cn } from 'cn'

// DESIGN.md, card / card-raised: rounded 18 px with a hairline edge, 16 px padding. `raised` is for a card that sits
// above another surface.
type HeadingLevel = 1 | 2 | 3 | 4 | 5 | 6

const cardVariants = cva(
  'flex flex-col gap-md rounded-lg border border-border p-lg type-body-md text-foreground',
  {
    variants: {
      variant: {
        default: 'bg-surface',
        raised: 'bg-surface-raised',
      },
    },
    defaultVariants: { variant: 'default' },
  },
)

function Card({
  className,
  variant,
  ...props
}: React.ComponentProps<'div'> & VariantProps<typeof cardVariants>) {
  return <div data-slot="card" className={cn(cardVariants({ variant, className }))} {...props} />
}

function CardHeader({ className, ...props }: React.ComponentProps<'div'>) {
  return (
    <div data-slot="card-header" className={cn('flex flex-col gap-xs', className)} {...props} />
  )
}

// An `h3` unless the page says otherwise: `level` puts the title at the level its place in the page needs.
function CardTitle({
  className,
  level = 3,
  children,
  ...props
}: React.ComponentProps<'h3'> & { level?: HeadingLevel }) {
  const Heading = `h${level}` as const
  return (
    <Heading data-slot="card-title" className={cn('type-headline-sm', className)} {...props}>
      {children}
    </Heading>
  )
}

function CardDescription({ className, ...props }: React.ComponentProps<'p'>) {
  return (
    <p
      data-slot="card-description"
      className={cn('type-body-sm text-muted-foreground', className)}
      {...props}
    />
  )
}

function CardContent({ className, ...props }: React.ComponentProps<'div'>) {
  return <div data-slot="card-content" className={cn(className)} {...props} />
}

export { Card, CardHeader, CardTitle, CardDescription, CardContent }
