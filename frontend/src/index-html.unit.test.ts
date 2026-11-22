import { copyFileSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

import { build } from 'vite'
import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'

const indexPath = new URL('../index.html', import.meta.url)
const siteUrl = 'https://rowlight.example'
const description =
  'Pick a Show, choose your Seats on a live seat map, pay, and get your tickets by email.'

// The page a crawler gets: `index.html` after Vite's build has put the site address in. Crawlers run no JavaScript, so
// what is in this file is all a link preview ever sees (E11). Only the HTML is built: the entry script is an empty file.
async function buildIndexHtml(): Promise<string> {
  const root = mkdtempSync(join(tmpdir(), 'index-html-'))
  try {
    mkdirSync(join(root, 'src'))
    copyFileSync(indexPath, join(root, 'index.html'))
    writeFileSync(join(root, 'src', 'main.tsx'), '')
    const result = await build({
      root,
      configFile: false,
      logLevel: 'silent',
      // The folder's own `.env` files and `public/` are not part of this build.
      envDir: root,
      publicDir: false,
      build: { write: false },
    })
    const results = Array.isArray(result) ? result : [result]
    const files = results.flatMap((one) => ('output' in one ? one.output : []))
    const page = files.find((file) => file.fileName === 'index.html')
    if (page?.type !== 'asset') throw new Error('the build made no index.html')
    return String(page.source)
  } finally {
    rmSync(root, { recursive: true })
  }
}

// The content of the one `<meta>` tag with this `name` or `property`; undefined when there is none.
function meta(html: string, key: string): string | undefined {
  const tags = html.match(/<meta\b[^>]*>/g) ?? []
  const tag = tags.find((one) => one.includes(`"${key}"`))
  return tag?.match(/content="([^"]*)"/)?.[1]
}

describe('the built index.html', () => {
  let html = ''
  beforeAll(async () => {
    vi.stubEnv('VITE_SITE_URL', siteUrl)
    html = await buildIndexHtml()
    vi.unstubAllEnvs()
  }, 30_000)

  it('has the app name as its title, for the moment before the first page', () => {
    // While the guard reads /me the router paints nothing (a pending `beforeLoad` has no screen), so the tab shows the
    // title of index.html until the first page sets its own: it must be the app's name, never empty or a leftover.
    expect(html).toContain('<title>Rowlight</title>')
  })

  it('has the language of its readers', () => {
    expect(html).toContain('<html lang="en-IN">')
  })

  it('describes the app, in the words the sign-in page uses', () => {
    expect(meta(html, 'description')).toBe(description)
    expect(meta(html, 'og:description')).toBe(description)
  })

  it('has the Open Graph tags of the page meant to be shared, with full addresses', () => {
    expect(meta(html, 'og:type')).toBe('website')
    expect(meta(html, 'og:site_name')).toBe('Rowlight')
    expect(meta(html, 'og:title')).toBe('Rowlight')
    expect(meta(html, 'og:url')).toBe('https://rowlight.example/sign-in')
    expect(meta(html, 'og:image')).toBe('https://rowlight.example/og-image.png')
    expect(meta(html, 'og:image:width')).toBe('1200')
    expect(meta(html, 'og:image:height')).toBe('630')
    expect(meta(html, 'og:image:alt')).toBe('Rowlight. Pick a Show. Choose your Seats.')
    expect(meta(html, 'twitter:card')).toBe('summary_large_image')
  })

  it('has the favicon set', () => {
    expect(html).toContain('<link rel="icon" href="/favicon.ico" sizes="32x32" />')
    expect(html).toContain('<link rel="icon" href="/favicon.svg" type="image/svg+xml" />')
    expect(html).toContain('<link rel="apple-touch-icon" href="/apple-touch-icon.png" />')
  })

  // Vite leaves a name it does not know as it is. The settings check stops a build with no address, so this cannot ship;
  // the test reads the result, in case a tag is ever written with a name the check does not list.
  it('has no setting left unreplaced', () => {
    expect(html).not.toContain('%VITE_')
  })
})

describe('the files a crawler and a browser ask for', () => {
  it('has a robots.txt that allows only the sign-in page and its preview image', () => {
    const robots = readFileSync(new URL('../public/robots.txt', import.meta.url), 'utf8')

    expect(robots).toBe('User-agent: *\nAllow: /sign-in\nAllow: /og-image.png\nDisallow: /\n')
  })

  // A path in `index.html` that has no file would answer with the app's own page (the rewrite of design 10).
  it.each(['favicon.ico', 'favicon.svg', 'apple-touch-icon.png', 'og-image.png'])(
    'has the file %s that index.html names',
    (name) => {
      expect(readFileSync(new URL(`../public/${name}`, import.meta.url)).length).toBeGreaterThan(0)
    },
  )
})

afterAll(() => {
  vi.unstubAllEnvs()
})
