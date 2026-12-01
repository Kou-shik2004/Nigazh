import { fileURLToPath } from 'node:url'

import tailwindcss from '@tailwindcss/vite'
import { tanstackRouter } from '@tanstack/router-plugin/vite'
import react from '@vitejs/plugin-react'
import { playwright } from '@vitest/browser-playwright'
import { msw } from 'msw/vite'
import { defineConfig } from 'vitest/config'

import { emulateReducedMotion, holdFonts, releaseFonts } from './src/test/commands.ts'

const alias = { '@': fileURLToPath(new URL('./src', import.meta.url)) }

export default defineConfig({
  test: {
    projects: [
      {
        resolve: { alias },
        test: {
          name: 'unit',
          environment: 'node',
          include: ['src/**/*.unit.test.ts'],
        },
      },
      {
        resolve: { alias },
        // Vite scans these files for their dependencies before the run starts. Without it Vite finds a new dependency in
        // the middle of a run, bundles it again and reloads the page, and the page then holds two copies of React
        // ("Invalid hook call"). Every source file is scanned: the scan from the test files alone did not reach the icons
        // that only the lazily loaded route pages import (Vitest's own message asks for `optimizeDeps.include`, which
        // is a list to keep).
        optimizeDeps: { entries: ['src/**/*.{ts,tsx}', '!src/**/*.unit.test.ts'] },
        // `worker-only`: the dev server of the browser run serves MSW's worker file. Nothing is put in `public/`, so
        // the file can never end up in a production build (the plugin is not in vite.config.ts either).
        plugins: [
          tailwindcss(),
          tanstackRouter({ target: 'react', autoCodeSplitting: true }),
          react(),
          msw({ mode: 'worker-only' }),
        ],
        test: {
          name: 'browser',
          include: ['src/**/*.browser.test.tsx'],
          setupFiles: ['src/test/setup.ts'],
          browser: {
            enabled: true,
            headless: true,
            provider: playwright(),
            instances: [{ browser: 'chromium' }],
            commands: { emulateReducedMotion, holdFonts, releaseFonts },
          },
        },
      },
    ],
  },
})
