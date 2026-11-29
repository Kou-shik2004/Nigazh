import { type QueryClient, QueryClientProvider } from '@tanstack/react-query'
import {
  createRoute,
  createRouter,
  lazyRouteComponent,
  type RouterHistory,
} from '@tanstack/react-router'

import { NotFoundScreen } from '@/components/failure-screen'
import { RouteError } from '@/components/route-error'
import type { DemoLogin } from '@/env'
import { clearFullPage } from '@/lib/page-state'
import { Route as rootRoute } from '@/routes/__root'
import { routeTree } from '@/routeTree.gen'

// The component page (frontend design 9) is not a file route: a file under src/routes/ is always in the generated
// route tree, so its path and its code would be in the production build. This route is made only when
// `import.meta.env.DEV` is true. Vite turns that into `false` in a production build, and the import beside it goes
// with it: it has to be this literal here, because a constant exported from another module (tried: `isDevBuild` in
// env.ts) left the page's code in `dist` as an unused file. 04-10 adds the build check to CI.
const devChildren = import.meta.env.DEV
  ? [
      createRoute({
        getParentRoute: () => rootRoute,
        path: '/dev/components',
        component: lazyRouteComponent(() => import('@/dev/components-page'), 'ComponentsPage'),
      }),
    ]
  : []
const tree = routeTree.addChildren([...Object.values(routeTree.children ?? {}), ...devChildren])

// The one place the router is made, once (frontend design 2): recreating it when a person signs in would reset its
// caches, so who is signed in arrives later, through `AppRouter`. Tests pass a memory history; the app uses the browser's.
export function createAppRouter({
  queryClient,
  history,
  demoLogins = [],
}: {
  queryClient: QueryClient
  history?: RouterHistory
  demoLogins?: DemoLogin[]
}) {
  const router = createRouter({
    routeTree: tree,
    history,
    context: { queryClient, auth: { isSignedIn: false }, demoLogins },
    defaultErrorComponent: RouteError,
    // An address that is no page. An unknown `/api/...` path never gets here: the API answers it with JSON (D2) and the
    // CDN rewrites only page paths (design 10).
    defaultNotFoundComponent: NotFoundScreen,
    // The same client the loaders fill through `context`, for the pages that read it with a hook.
    Wrap: ({ children }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    ),
    defaultPreload: 'intent',
    defaultPreloadStaleTime: 0,
    scrollRestoration: true,
    // A route's loading screen appears only after 200 ms (the library's default is a second) and then stays the
    // library's 500 ms (frontend design 4, Page states).
    defaultPendingMs: 200,
  })
  // A full-page failure from a mutation (`lib/page-state.ts`) ends when the person goes to another page.
  router.subscribe('onBeforeNavigate', clearFullPage)
  return router
}

declare module '@tanstack/react-router' {
  interface Register {
    router: ReturnType<typeof createAppRouter>
  }
}
