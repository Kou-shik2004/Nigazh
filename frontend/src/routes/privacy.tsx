import { createFileRoute } from '@tanstack/react-router'

import { LegalPage } from '@/components/legal-page'
import { pageHead } from '@/lib/page-head'
import { strings } from '@/strings'

// Public (frontend design 2): the notice must be readable before anyone signs in.
export const Route = createFileRoute('/privacy')({
  head: () => pageHead(strings.pages.privacy),
  component: () => <LegalPage title={strings.pages.privacy} {...strings.legal.privacy} />,
})
