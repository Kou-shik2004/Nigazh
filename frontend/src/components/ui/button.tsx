import { Button as ButtonPrimitive } from '@base-ui/react/button'
import { cva, type VariantProps } from 'class-variance-authority'
import { cn } from 'cn'

// DESIGN.md, button-primary / button-secondary / button-destructive: a 44 px pill; `ghost` is a quiet pill for the
// header; `link` is the `link` component (14 px text style, no pill). Each variant names its own type style, because
// `cn` does not know our `type-*` classes and cannot drop one that another sets. Every one changes on hover and press
// (Interaction states); the focus ring is the global `:focus-visible` rule in app.css.
// - Disabled: `disabled` alone is a native disabled button (50%, out of the tab order).
// - Disabled with a reason: add `focusableWhenDisabled`, so the button stays in the tab order and a tooltip can say why.
// - Loading: `disabled focusableWhenDisabled aria-busy` and a <Spinner /> before the label. It keeps full opacity: the
//   label is a status the person must read, and focus stays on the button when a submit starts.
const pill = 'rounded-full type-label-lg whitespace-nowrap'
const buttonVariants = cva(
  'inline-flex shrink-0 items-center justify-center gap-sm select-none transition-all active:scale-97 disabled:pointer-events-none disabled:opacity-50 data-disabled:cursor-default data-disabled:opacity-50 aria-busy:data-disabled:opacity-100 [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*="size-"])]:size-4',
  {
    variants: {
      variant: {
        primary: `${pill} bg-primary text-primary-foreground hover:-translate-y-0.5 hover:shadow-glow hover:brightness-110 disabled:not-aria-busy:bg-surface-raised disabled:not-aria-busy:text-muted-foreground disabled:not-aria-busy:opacity-100 data-disabled:not-aria-busy:bg-surface-raised data-disabled:not-aria-busy:text-muted-foreground data-disabled:not-aria-busy:opacity-100`,
        secondary: `${pill} border border-border-input bg-surface text-foreground hover:border-foreground hover:bg-surface-raised`,
        destructive: `${pill} bg-destructive text-destructive-foreground hover:-translate-y-0.5 hover:brightness-110`,
        // The button that opens a question before a dangerous action: quiet, so a column of them does not shout.
        danger: `${pill} border border-destructive text-destructive hover:bg-destructive hover:text-destructive-foreground`,
        ghost: `${pill} text-muted-foreground hover:bg-surface-raised hover:text-foreground`,
        link: 'rounded-sm type-label-lg text-primary underline-offset-4 hover:underline',
      },
      size: {
        default: 'h-11 px-4.5',
        lg: 'h-12 px-2xl',
        // `lg` for a label that is a sentence (a date in it): it wraps instead of widening a phone's page.
        sentence: 'h-auto min-h-12 px-lg py-sm text-center whitespace-normal',
        // The header's links: tighter on a phone, so they share one row.
        nav: 'h-11 px-md lg:px-4.5',
        icon: 'size-11',
        // For a link-looking button inside a line of text: the text sets its size.
        inline: 'h-auto px-0',
      },
    },
    defaultVariants: { variant: 'primary', size: 'default' },
  },
)

function Button({
  className,
  variant,
  size,
  ...props
}: ButtonPrimitive.Props & VariantProps<typeof buttonVariants>) {
  return (
    <ButtonPrimitive
      data-slot="button"
      className={cn(buttonVariants({ variant, size, className }))}
      {...props}
    />
  )
}

// `buttonVariants` is also for a link that looks like a button: a link goes somewhere, so it must stay a link for a screen
// reader (a `Button` rendered as an `<a>` is announced as a button).
export { Button, buttonVariants }
