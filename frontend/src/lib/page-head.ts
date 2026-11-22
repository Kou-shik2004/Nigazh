import { strings } from '@/strings'

// The tab title of a page, `<Page> · <App name>` (frontend design 8, E11): never a secret or an email. Every route
// passes its name through here from its `head`, so the pattern is written once.
export function pageHead(page: string) {
  return { meta: [{ title: `${page} · ${strings.appName}` }] }
}
