import { SpinnerIcon } from '@phosphor-icons/react/dist/csr/Spinner'
import { cn } from 'cn'

// Progress after an action (a submit, a reload). It is only a picture: a loading button says it with `aria-busy` and
// its text, and a spinner on its own sits inside an element with `role="status"` and a name. Under
// `prefers-reduced-motion` app.css stops the spin.
function Spinner({ className, ...props }: React.ComponentProps<typeof SpinnerIcon>) {
  return (
    <SpinnerIcon
      data-slot="spinner"
      aria-hidden="true"
      className={cn('size-4 animate-spin', className)}
      {...props}
    />
  )
}

export { Spinner }
