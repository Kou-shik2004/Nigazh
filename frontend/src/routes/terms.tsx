import { createFileRoute } from '@tanstack/react-router'

import { LegalPage } from '@/components/legal-page'
import { pageHead } from '@/lib/page-head'
import { strings } from '@/strings'

// Public (frontend design 2): the terms are read before an account is made.
export const Route = createFileRoute('/terms')({
  head: () => pageHead(strings.pages.terms),
  component: () => <LegalPage title={strings.pages.terms} {...strings.legal.terms} />,
})
