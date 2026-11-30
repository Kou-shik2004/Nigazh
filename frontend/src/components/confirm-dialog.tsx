import { AlertDialog } from '@base-ui/react/alert-dialog'

import { FormError } from '@/components/form-error'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'

// The app's one question before an action that cannot be undone (frontend design 4, Confirmations; standard 11): the
// consequence in one sentence, and a refusal said inside. Base UI's alert dialog keeps the focus inside, gives it back
// to the trigger, and does not close on a click outside. While the answer is on its way nothing in it can be used and
// it cannot be left.
export function ConfirmDialog({
  trigger,
  title,
  consequence,
  confirm,
  keep,
  pending,
  confirmDisabled = false,
  error,
  open,
  onOpenChange,
  onConfirm,
}: {
  // Left out when something other than a button asks (a navigation).
  trigger?: string
  title: string
  consequence: string
  confirm: string
  keep: string
  pending: boolean
  // The consequence is not known yet, so it cannot be agreed to.
  confirmDisabled?: boolean
  error: string | null
  open: boolean
  onOpenChange: (open: boolean) => void
  onConfirm: () => void
}) {
  return (
    <AlertDialog.Root
      open={open}
      onOpenChange={(next) => (pending ? undefined : onOpenChange(next))}
    >
      {trigger && (
        <AlertDialog.Trigger render={<Button variant="destructive" />}>
          {trigger}
        </AlertDialog.Trigger>
      )}
      <AlertDialog.Portal>
        <AlertDialog.Backdrop className="fixed inset-0 bg-background/80" />
        <AlertDialog.Viewport className="fixed inset-0 flex items-center justify-center p-lg">
          <AlertDialog.Popup className="flex max-h-full w-full max-w-prose flex-col gap-lg overflow-y-auto rounded-lg border border-border bg-surface p-xl shadow-lift">
            <AlertDialog.Title className="type-headline-sm">{title}</AlertDialog.Title>
            <AlertDialog.Description className="type-body-md">
              {consequence}
            </AlertDialog.Description>
            {error && <FormError message={error} />}
            <div className="flex flex-wrap justify-end gap-md">
              <AlertDialog.Close render={<Button variant="secondary" />} disabled={pending}>
                {keep}
              </AlertDialog.Close>
              <Button
                variant="destructive"
                disabled={pending || confirmDisabled}
                focusableWhenDisabled
                aria-busy={pending}
                onClick={onConfirm}
              >
                {pending && <Spinner />}
                {confirm}
              </Button>
            </div>
          </AlertDialog.Popup>
        </AlertDialog.Viewport>
      </AlertDialog.Portal>
    </AlertDialog.Root>
  )
}
