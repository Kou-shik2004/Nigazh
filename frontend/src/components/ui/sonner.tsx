import { CheckCircleIcon } from '@phosphor-icons/react/dist/csr/CheckCircle'
import { XCircleIcon } from '@phosphor-icons/react/dist/csr/XCircle'
import { Toaster as Sonner, type ToasterProps } from 'sonner'

// Sonner's own look is switched off (`unstyled`) and the toast is dressed with the tokens: a raised surface with a
// hairline edge, no shadow. The theme is fixed: the app is dark only (DESIGN.md, Overview).
function Toaster({ ...props }: ToasterProps) {
  return (
    <Sonner
      theme="dark"
      icons={{
        success: <CheckCircleIcon className="size-5 text-foreground" aria-hidden="true" />,
        error: <XCircleIcon className="size-5 text-destructive" aria-hidden="true" />,
      }}
      toastOptions={{
        unstyled: true,
        classNames: {
          toast:
            'flex w-full items-center gap-md rounded-sm border border-border bg-surface-raised p-lg type-body-sm text-foreground',
        },
      }}
      {...props}
    />
  )
}

export { Toaster }
