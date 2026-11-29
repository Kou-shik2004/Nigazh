import { useMutation } from '@tanstack/react-query'

import { bookingsDownloadTicket } from '@/client/sdk.gen'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'
import { ApiError, errorText } from '@/lib/errors'
import { strings } from '@/strings'

// One Ticket's PDF, built by the server on each download (3.19).
export function TicketDownload({ ticketId, name }: { ticketId: string; name: string }) {
  const download = useMutation({
    meta: { handledCodes: ['TICKET_NOT_VALID'] },
    mutationFn: async () => {
      const { data } = await bookingsDownloadTicket({
        path: { ticketId },
        parseAs: 'blob',
        throwOnError: true,
      })
      const url = URL.createObjectURL(data as unknown as Blob)
      const link = document.createElement('a')
      link.href = url
      link.download = `ticket-${name}.pdf`
      link.click()
      URL.revokeObjectURL(url)
    },
  })
  const refused = download.error instanceof ApiError && download.error.code === 'TICKET_NOT_VALID'
  return (
    <div className="flex flex-col items-start gap-xs">
      <Button
        variant="secondary"
        aria-label={strings.bookings.downloadOf(name)}
        disabled={download.isPending}
        focusableWhenDisabled
        aria-busy={download.isPending}
        onClick={() => download.mutate()}
      >
        {download.isPending && <Spinner />}
        {strings.bookings.download}
      </Button>
      {refused && (
        <p role="alert" className="type-body-sm text-destructive">
          {errorText(download.error)}
        </p>
      )}
    </div>
  )
}
