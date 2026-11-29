import { createFileRoute, Outlet } from '@tanstack/react-router'

import { AdminNav } from '@/features/admin/admin-nav'
import { forbidden } from '@/lib/errors'
import { meOptions } from '@/lib/me'

// The Admin area (frontend design 2): only the Admin sees it. The API checks every call as well (3.23). A crash inside
// it is caught by the router's default error component, inside the page (frontend design 7).
export const Route = createFileRoute('/_authed/_admin')({
  beforeLoad: async ({ context }) => {
    const me = await context.queryClient.ensureQueryData(meOptions())
    if (me.role !== 'admin') throw forbidden()
  },
  component: AdminArea,
})

function AdminArea() {
  return (
    <div className="flex flex-col gap-xl">
      <AdminNav />
      <Outlet />
    </div>
  )
}
