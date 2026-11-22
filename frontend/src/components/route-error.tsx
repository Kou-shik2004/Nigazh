import type { ErrorComponentProps } from '@tanstack/react-router'

import { errorText } from '@/lib/errors'

// What the router shows in place of a page that failed to load (frontend design 2). With a default error component each
// route has its own boundary, so an error in a guard's `beforeLoad` is shown here, inside the root layout: the header, the
// footer (help in the same place on every page, WCAG 3.2.6) and the tab title (the root's `head`) are all still there.
//
// Plain on purpose: 04-08 builds the real error pages (the suspended account, access denied, the request ID with a copy
// button, "back soon") on this same seam.
export function RouteError({ error }: ErrorComponentProps) {
  return (
    <p role="alert" className="type-body-lg">
      {errorText(error)}
    </p>
  )
}
