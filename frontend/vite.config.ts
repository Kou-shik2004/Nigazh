import babel from '@rolldown/plugin-babel'
import { sentryVitePlugin } from '@sentry/bundler-plugins/vite'
import tailwindcss from '@tailwindcss/vite'
import { tanstackRouter } from '@tanstack/router-plugin/vite'
import react, { reactCompilerPreset } from '@vitejs/plugin-react'
import { defineConfig, loadEnv, type Plugin } from 'vite'

import { parseEnv } from './src/env.ts'

// Workaround for a known bug (getsentry/sentry-javascript #26658; getsentry/toolkit #2248, #2449). Vite 8's minifier
// rewrites the debug ID snippet that Sentry's plugin injects so that its two ids sit in backticks. The `sentry` tool
// the plugin uploads with (0.49.0) only knows quotes, so it adds a second snippet to its upload copy and shifts the
// map by one line: every frame in Sentry then names the wrong code. Quotes again, one character for one character, so
// no map position moves. Delete this when `sentry` 0.50.0 (it fixes this; published 18 Nov 2026) is past `.npmrc`'s
// 7-day wait (25 Nov): override `sentry` to 0.50.0 in package.json, and run the crash proof of 04-10 again.
function quoteSentryDebugIds(): Plugin {
  return {
    name: 'quote-sentry-debug-ids',
    apply: 'build',
    generateBundle(_options, bundle) {
      for (const output of Object.values(bundle)) {
        if (output.type !== 'chunk') continue
        output.code = output.code.replace(
          /`((?:sentry-dbid-)?[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})`/g,
          '"$1"',
        )
      }
    },
  }
}

// Opens the connections to Clerk's host while the app's own script downloads: Clerk's scripts and calls come one after
// another before a guarded page can render (V1.1 15). The host is in the publishable key, as Clerk's
// `parsePublishableKey` reads it: the part after `pk_live_` or `pk_test_`, base64, ending in `$`. Clerk loads its
// scripts with `crossorigin="anonymous"` and calls its API with cookies, and a browser keeps the two kinds of connection
// apart, so there is one link for each. Read when the page is built or served, not when the config loads: knip loads
// it with a placeholder key that is no base64.
// Each Phosphor icon module draws its icon in all six weights and picks one when it renders, so all six ship
// (phosphor-icons/react#148, open). The app draws only `regular` (the default) and `fill`, so the build cuts the other
// four from each icon: about 5 kB brotli of the first page (V1.1 15). A new weight must be added to `keptWeights`, or
// that icon renders empty. The build fails if Phosphor's file layout changes. The same transform as reactive-resume's
// `vite.config.ts` (MIT); development keeps every weight, because Vite pre-bundles dependencies there.
const keptWeights = new Set(['regular', 'fill'])
function keepIconWeights(): Plugin {
  return {
    name: 'keep-icon-weights',
    apply: 'build',
    transform: {
      filter: { id: /@phosphor-icons[\\/]react[\\/]dist[\\/]defs[\\/]/ },
      handler(code, id) {
        // An entry is `\n  [\n    "bold",\n    ...\n  ]`, its content indented deeper.
        const kept = new Set<string>()
        const result = code.replaceAll(
          /\n {2}\[\n {4}"(\w+)",[\s\S]*?\n {2}\],?/g,
          (entry, weight: string) => {
            if (!keptWeights.has(weight)) return ''
            kept.add(weight)
            return entry
          },
        )
        if (kept.size !== keptWeights.size || result.length === code.length) {
          throw new Error(`keep-icon-weights: unexpected Phosphor layout in ${id}`)
        }
        return { code: result, map: null }
      },
    },
  }
}

function preconnectClerk(publishableKey: string): Plugin {
  return {
    name: 'preconnect-clerk',
    transformIndexHtml: () => {
      const host = atob(publishableKey.split('_')[2] ?? '').replace(/\$$/, '')
      const href = `https://${host}`
      return [
        {
          tag: 'link',
          attrs: { rel: 'preconnect', href, crossorigin: '' },
          injectTo: 'head-prepend',
        },
        { tag: 'link', attrs: { rel: 'preconnect', href }, injectTo: 'head-prepend' },
      ]
    },
  }
}

export default defineConfig(({ mode }) => {
  // dev and build stop here, with a message naming every missing or wrong setting (frontend design 7, E9).
  const env = parseEnv(loadEnv(mode, import.meta.dirname, 'VITE_'))
  // Only a production build that has the token makes source maps and uploads them (E8). A build without it (a laptop,
  // a Dependabot pull request, which gets no secrets) makes none, so there is nothing to leak. CI requires the token
  // on every push, so a main build can never ship without its maps in Sentry.
  const uploadMaps = env.VITE_ENVIRONMENT === 'production' && Boolean(process.env.SENTRY_AUTH_TOKEN)
  // One folder per build, so CI keeps the staging and the production build of one commit side by side (E14).
  const outDir = `dist/${env.VITE_ENVIRONMENT}`

  return {
    // Sentry's own flags (its tree-shaking docs): its debug logging and its tracing are left out of the bundle. The
    // browser's tracing is Faro's (E8). They keep the first page inside its budget (`.size-limit.mjs`).
    define: { __SENTRY_DEBUG__: false, __SENTRY_TRACING__: false },
    build: {
      outDir,
      // `hidden` writes the maps without a `sourceMappingURL` comment in the code. They are deleted after the upload
      // (below), and `scripts/check-build.sh` fails the job if any is left.
      sourcemap: uploadMaps ? 'hidden' : false,
      // Vite writes it to `<outDir>/.vite/manifest.json` and refuses a path outside `outDir`. It names every source file,
      // so CI moves it out of the folder to publish (`.github/workflows/frontend.yml`) and `scripts/check-build.sh` fails
      // if it is still there. It feeds the size budget (`.size-limit.mjs`) and the deploy (layer D).
      manifest: true,
      // Zod and our setting for it (`lib/zod-jitless`) go into one chunk, so the setting has run before any chunk that
      // builds a schema. Left to the bundler, a chunk shared by the entry and a page can run before `main.tsx`'s first
      // import: Zod then tries `new Function`, which the page's policy reports as a violation (`e2e/edge.spec.ts`).
      rolldownOptions: {
        output: {
          codeSplitting: {
            // Everything the entry loads at once goes into one chunk: left apart, each new page splits it into more small
            // files, which compress worse and push the first page over its budget (`.size-limit.mjs`).
            groups: [
              { name: 'zod', test: /node_modules\/zod\/|lib\/zod-jitless/, priority: 2 },
              { name: 'initial', tags: ['$initial'], priority: 1 },
            ],
          },
        },
      },
    },
    plugins: [
      tailwindcss(),
      // Before the React plugin (TanStack's docs): it writes src/routeTree.gen.ts and splits each route's code.
      tanstackRouter({ target: 'react', autoCodeSplitting: true }),
      react(),
      babel({ presets: [reactCompilerPreset()] }),
      preconnectClerk(env.VITE_CLERK_PUBLISHABLE_KEY),
      keepIconWeights(),
      // Last in the list, as Sentry's docs say.
      ...(uploadMaps
        ? [
            quoteSentryDebugIds(),
            sentryVitePlugin({
              org: process.env.SENTRY_ORG,
              project: process.env.SENTRY_PROJECT,
              url: process.env.SENTRY_URL,
              authToken: process.env.SENTRY_AUTH_TOKEN,
              telemetry: false,
              release: { name: env.VITE_RELEASE },
              sourcemaps: { filesToDeleteAfterUpload: [`${outDir}/**/*.map`] },
            }),
          ]
        : []),
    ],
    resolve: { alias: { '@': `${import.meta.dirname}/src` } },
    server: {
      // The dev server runs in the Compose `web` service (frontend design 10, E15), so it listens on every address
      // of the container; Compose publishes the port on 127.0.0.1 only.
      host: true,
      port: 5173,
      strictPort: true,
      // The same relative `/api/...` paths as production. `changeOrigin: false` spelled out: Vite turns it on for
      // the string shorthand, and then the API would see `Host: api:8000` and refuse it. It must see the
      // browser's own Host (`localhost`), as it sees the site's own host behind CloudFront and Nginx.
      proxy: { '/api': { target: 'http://api:8000', changeOrigin: false } },
    },
  }
})
