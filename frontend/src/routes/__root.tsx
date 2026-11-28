import type { QueryClient } from '@tanstack/react-query'
import { createRootRouteWithContext, HeadContent, Outlet } from '@tanstack/react-router'

import { AppShell } from '@/components/app-shell'
import { FullPageState } from '@/components/full-page-state'
import { Toaster } from '@/components/ui/sonner'
import { TooltipProvider } from '@/components/ui/tooltip'
import type { DemoLogin } from '@/env'
import { pageHead } from '@/lib/page-head'
import { useFullPage } from '@/lib/page-state'
import { reloadPage } from '@/lib/reload'
import { strings } from '@/strings'

// What every route can read (frontend design 2): the one query client, and who is signed in. `auth` is put in by
// `AppRouter` once Clerk has answered; the router is made once and never again (TanStack's Clerk guide).
export type RouterContext = {
  queryClient: QueryClient
  auth: { isSignedIn: boolean }
  // The demo logins of this build (3.27), from the settings; the sign-in page shows them.
  demoLogins: DemoLogin[]
}

export const Route = createRootRouteWithContext<RouterContext>()({
  // The title of a route that sets none of its own; each page sets `<Page> · <App name>` (`lib/page-head.ts`), and the
  // deepest route's title wins. When a route failed to load and none above it names itself (a guard, which is not a page),
  // the error's name is the title, so the tab never keeps the page before it. The router runs `head` after the load, with
  // every match and its status.
  head: ({ matches }) => {
    // An address that matches no route marks its match `_notFound` (the match keeps status `success`); a route that
    // throws `notFound()` has status `notFound`. Both show the 404 page.
    if (matches.some((match) => match.status === 'notFound' || match._notFound)) {
      return pageHead(strings.pages.notFound)
    }
    return matches.some((match) => match.status === 'error')
      ? pageHead(strings.pages.error)
      : { meta: [{ title: strings.appName }] }
  },
  component: RootLayout,
})

function RootLayout() {
  // A failure from a mutation replaces the page, whichever page it is (`lib/page-state.ts`).
  const fullPage = useFullPage()
  // From the router's context, so only a signed-in page asks anything of Clerk.
  const signedIn = Route.useRouteContext({ select: (context) => context.auth.isSignedIn })
  return (
    <TooltipProvider>
      <HeadContent />
      <AppShell signedIn={signedIn}>
        {fullPage ? <FullPageState failure={fullPage} onReload={reloadPage} /> : <Outlet />}
      </AppShell>
      <Toaster />
    </TooltipProvider>
  )
}
