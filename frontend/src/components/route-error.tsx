import { type ErrorComponentProps, useRouter } from '@tanstack/react-router'

import { FailureScreen } from '@/components/failure-screen'
import { failureOf } from '@/lib/failure'
import { reloadPage } from '@/lib/reload'

// What the router shows in place of a page that failed to load or crashed (frontend design 7, E8). With a default error
// component each route has its own boundary, so an error in a guard's `beforeLoad` is shown here, inside the root layout:
// the header, the footer (help in the same place on every page, WCAG 3.2.6) and the tab title (the root's `head`) are all
// still there. The screen is picked by what the error is (`lib/failure.ts`); a bug of ours was already sent to Sentry by
// React's `onCaughtError` hook (`lib/sentry.ts`), so nothing is reported here.
export function RouteError({ error, reset }: ErrorComponentProps) {
  const router = useRouter()
  return (
    <>
      <FailureScreen
        failure={failureOf(error)}
        onReload={reloadPage}
        // A failed load stays failed until it is loaded again; `reset` alone would show the same error.
        onTryAgain={() => {
          reset()
          void router.invalidate()
        }}
      />
      {/* Only in development: a stack trace tells a person nothing they can use, and shows how the code is built. */}
      {import.meta.env.DEV && error instanceof Error && (
        <pre className="mt-lg max-w-full overflow-x-auto type-label-sm">{error.stack}</pre>
      )}
    </>
  )
}
