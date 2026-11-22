import { useState } from 'react'

import { Button } from '@/components/ui/button'
import { strings } from '@/strings'

// The request ID of a failed call, as text a person can select, with a button that copies it (frontend design 3, E3).
// The clipboard can be refused (no permission, an insecure page) or missing, so the person is always told which it was,
// in a live region that is in the page from the start: a region that appears with its text is not announced.
export function RequestId({ id }: { id: string }) {
  const [copy, setCopy] = useState<'idle' | 'copied' | 'refused'>('idle')

  async function copyId() {
    try {
      await navigator.clipboard.writeText(id)
      setCopy('copied')
    } catch {
      setCopy('refused')
    }
  }

  return (
    <div className="flex flex-col items-center gap-xs">
      <p className="type-body-sm text-muted-foreground">
        {strings.failures.requestId.label}: <code className="select-text type-label-md">{id}</code>
      </p>
      <Button variant="secondary" onClick={() => void copyId()}>
        {strings.failures.requestId.copy}
      </Button>
      <output aria-live="polite" className="type-body-sm text-muted-foreground">
        {copy === 'copied' && strings.failures.requestId.copied}
        {copy === 'refused' && strings.failures.requestId.copyFailed}
      </output>
    </div>
  )
}
