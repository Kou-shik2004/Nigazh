import { toast } from 'sonner'

// The one way to show a message (react.md, One way to do each thing): no file calls Sonner's `toast` itself.
export function toastError(message: string): void {
  toast.error(message)
}
