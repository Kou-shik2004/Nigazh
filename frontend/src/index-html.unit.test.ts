import { readFileSync } from 'node:fs'

import { expect, it } from 'vitest'

// While the guard reads /me the router paints nothing (a pending `beforeLoad` has no screen), so the tab shows the title
// of index.html until the first page sets its own: it must be the app's name, never empty or a leftover (E11).
it('has the app name as its title, for the moment before the first page', () => {
  const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8')

  expect(html).toContain('<title>Rowlight</title>')
})
