import type { QueryClient } from '@tanstack/react-query'
import { createRootRouteWithContext, HeadContent, Outlet } from '@tanstack/react-router'

import { AppShell } from '@/components/app-shell'
import { Toaster } from '@/components/ui/sonner'
import { TooltipProvider } from '@/components/ui/tooltip'
import { pageHead } from '@/lib/page-head'
import { strings } from '@/strings'

// What every route can read (frontend design 2): the one query client, and who is signed in. `auth` is put in by
// `AppRouter` once Clerk has answered; the router is made once and never again (TanStack's Clerk guide).
export type RouterContext = {
  queryClient: QueryClient
  auth: { isSignedIn: boolean }
}

export const Route = createRootRouteWithContext<RouterContext>()({
  // The title of a route that sets none of its own; each page sets `<Page> · <App name>` (`lib/page-head.ts`), and the
  // deepest route's title wins. When a route failed to load and none above it names itself (a guard, which is not a page),
  // the error's name is the title, so the tab never keeps the page before it. The router runs `head` after the load, with
  // every match and its status.
  head: ({ matches }) =>
    matches.some((match) => match.status === 'error')
      ? pageHead(strings.pages.error)
      : { meta: [{ title: strings.appName }] },
  component: RootLayout,
})

function RootLayout() {
  return (
    <TooltipProvider>
      <HeadContent />
      <AppShell>
        <Outlet />
      </AppShell>
      <Toaster />
    </TooltipProvider>
  )
}
