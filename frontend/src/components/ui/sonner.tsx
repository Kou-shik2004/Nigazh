import { CheckCircleIcon } from '@phosphor-icons/react/dist/csr/CheckCircle'
import { XCircleIcon } from '@phosphor-icons/react/dist/csr/XCircle'
import { Toaster as Sonner, type ToasterProps } from 'sonner'

import { useThemeStore } from '@/lib/theme'

// Sonner's own look is switched off (`unstyled`) and the toast is dressed with the tokens: a raised surface with a
// hairline edge, lifted off the page. The tokens follow the theme by themselves.
function Toaster({ ...props }: ToasterProps) {
  const theme = useThemeStore((state) => state.theme)
  return (
    <Sonner
      theme={theme}
      icons={{
        success: <CheckCircleIcon className="size-5 text-foreground" aria-hidden="true" />,
        error: <XCircleIcon className="size-5 text-destructive" aria-hidden="true" />,
      }}
      toastOptions={{
        unstyled: true,
        classNames: {
          toast:
            'flex w-full items-center gap-md rounded-md border border-border bg-surface-raised p-lg type-body-sm text-foreground shadow-lift',
        },
      }}
      {...props}
    />
  )
}

export { Toaster }
