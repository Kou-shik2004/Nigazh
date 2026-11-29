import { Turnstile } from '@/components/turnstile'
import { ApiError } from '@/lib/errors'
import { strings } from '@/strings'

// After odd behaviour the server asks for a check before it reserves (3.8): the same reserve is sent again with the
// widget's token. The widget, and its script, are there only while this answer is.
export function ReserveCheck({
  error,
  onToken,
}: {
  error: unknown
  onToken: (token: string) => void
}) {
  if (!(error instanceof ApiError) || error.code !== 'CAPTCHA_REQUIRED') return null
  return (
    <div
      ref={(element) => element?.scrollIntoView({ block: 'nearest' })}
      className="flex flex-col items-start gap-sm rounded-sm bg-surface-raised p-lg"
    >
      <p role="alert">{strings.errorTexts.CAPTCHA_REQUIRED}</p>
      <Turnstile action="reserve" onToken={onToken} />
    </div>
  )
}
