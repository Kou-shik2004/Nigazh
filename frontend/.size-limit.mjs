import { readFileSync } from 'node:fs'

// The bundle budget (frontend design 9, Bundle budget; standard 11, Assets and runtime). It measures the production
// build, in brotli (the plugin's default), and it reads the files from Vite's manifest because their names carry a hash.
// CI moves the manifest out of the folder to publish, so it sits beside the build (`.github/workflows/frontend.yml`).
const manifest = JSON.parse(readFileSync('dist/production.manifest.json', 'utf8'))

// The JavaScript a first visit downloads: the entry and what it loads at once, plus the chunk of the first page's route.
// A key that is not in the manifest throws, so renaming a route can never leave the budget measuring nothing.
function chunkFiles(key, seen = new Set()) {
  const chunk = manifest[key]
  if (chunk === undefined) throw new Error(`size-limit: ${key} is not in the build's manifest`)
  if (seen.has(key)) return seen
  seen.add(key)
  for (const imported of chunk.imports ?? []) chunkFiles(imported, seen)
  return seen
}

// The first page's route chunk. 04-11 makes the Show list and changes this key to its route.
const firstPageRoute = 'src/routes/_authed/index.tsx?tsr-split=component'
const keys = new Set([...chunkFiles('index.html'), ...chunkFiles(firstPageRoute)])

export default [
  {
    name: 'first page JavaScript (production, brotli)',
    path: [...keys].map((key) => `dist/production/${manifest[key].file}`),
    // Frontend design 9: at most 250 KB, and a lower first build sets the limit to its size plus 10%. The first build
    // (22 Nov, entry and the signed-in page's chunk, Sentry's SDK included) was 196.2 kB: 196.2 x 1.1 = 215.8, so 216 kB.
    limit: '216 kB',
  },
]
