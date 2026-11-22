import { createFileRoute } from '@tanstack/react-router'

import { strings } from '@/strings'

export const Route = createFileRoute('/')({ component: Home })

// A placeholder until 04-11 sends the index page to /shows.
function Home() {
  return <h1 className="type-display-sm">{strings.appName}</h1>
}
