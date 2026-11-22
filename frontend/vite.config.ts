import babel from '@rolldown/plugin-babel'
import tailwindcss from '@tailwindcss/vite'
import { tanstackRouter } from '@tanstack/router-plugin/vite'
import react, { reactCompilerPreset } from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'

import { parseEnv } from './src/env.ts'

export default defineConfig(({ mode }) => {
  // dev and build stop here, with a message naming every missing or wrong setting (frontend design 7, E9).
  parseEnv(loadEnv(mode, import.meta.dirname, 'VITE_'))

  return {
    plugins: [
      tailwindcss(),
      // Before the React plugin (TanStack's docs): it writes src/routeTree.gen.ts and splits each route's code.
      tanstackRouter({ target: 'react', autoCodeSplitting: true }),
      react(),
      babel({ presets: [reactCompilerPreset()] }),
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
