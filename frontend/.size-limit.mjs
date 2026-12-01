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

// The first page's route chunk: the Show list, where `/` leads (04-11).
const firstPageRoute = 'src/routes/_authed/shows/index.tsx?tsr-split=component'
const keys = new Set([...chunkFiles('index.html'), ...chunkFiles(firstPageRoute)])

// Faro's SDK loads beside the first page, with `import()` (14-01), so the first page does not wait for it. A first visit
// still downloads it, so it has a budget of its own: what it adds to the first page's files.
const faroFiles = [...chunkFiles('src/lib/faro-sdk.ts')].filter((key) => !keys.has(key))
// The seat map page's own files (its route chunk, with the canvas), on top of the first page's (frontend design 9).
const seatMapRoute = 'src/routes/_authed/shows/$showId/seats.tsx?tsr-split=component'
const seatMapFiles = [...chunkFiles(seatMapRoute)].filter((key) => !keys.has(key))
const paths = (chunks) => [...chunks].map((key) => `dist/production/${manifest[key].file}`)

export default [
  {
    name: 'first page JavaScript (production, brotli)',
    path: paths(keys),
    // Frontend design 9: at most 250 KB. The redesigned first page measured 248.5 kB (1 Dec, 20-01), so the limit is
    // the design's maximum (Koushik, 1 Dec): the next addition to the first page must load later or replace something.
    // Only CI's production build has Sentry's debug IDs (it holds the token): a build without them reads about 1.6 kB
    // low. With them the first page measured 248.9 kB (1 Dec), after Sentry's tree-shaking flags (`vite.config.ts`).
    limit: '250 kB',
  },
  {
    name: 'Faro JavaScript (production, brotli)',
    path: paths(faroFiles),
    // 57.7 kB when added (29 Nov, 14-01): 57.7 x 1.1 = 63.5, so 64 kB.
    limit: '64 kB',
  },
  {
    name: 'seat map route JavaScript (production, brotli)',
    path: paths(seatMapFiles),
    // Frontend design 9: the seat map route at most 60 KB more than the first page.
    limit: '60 kB',
  },
]
