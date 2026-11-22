import {
  createRoute,
  createRouter,
  lazyRouteComponent,
  type RouterHistory,
} from '@tanstack/react-router'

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

// The one place the router is made. Tests pass a memory history; the app uses the browser's (the default).
export function createAppRouter(history?: RouterHistory) {
  return createRouter({ routeTree: tree, history })
}

declare module '@tanstack/react-router' {
  interface Register {
    router: ReturnType<typeof createAppRouter>
  }
}
