import { createFileRoute, redirect } from '@tanstack/react-router'

// The index page is the Show list (frontend design 2). The guard above runs first, so a signed-out visit goes to
// sign-in before it gets here.
export const Route = createFileRoute('/_authed/')({
  beforeLoad: () => {
    throw redirect({ to: '/shows' })
  },
})
