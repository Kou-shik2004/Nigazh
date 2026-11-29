import { existsSync } from 'node:fs'

import { defineConfig, devices } from '@playwright/test'

// The browser tests (frontend design 10, E16): Playwright against the built frontend served by Nginx (`edge`, port 8080)
// and the real stack. Settings come from the process environment; on a laptop they also come from the repo's `.env`, where
// the Clerk keys already are. Clerk's test helpers want the names `CLERK_PUBLISHABLE_KEY` and `CLERK_SECRET_KEY`, and
// `.env` names the secret one for the API.
const dotenv = new URL('../.env', import.meta.url)
if (existsSync(dotenv)) process.loadEnvFile(dotenv)
process.env.CLERK_SECRET_KEY ??= process.env.CONCERT_ACCOUNTS_CLERK_SECRET_KEY

// Chromium runs on every push; Firefox and WebKit run on `main` only (E16): the CI job sets this.
const allBrowsers = process.env.E2E_ALL_BROWSERS === 'true'
const signedIn = { storageState: 'playwright/.clerk/buyer.json' }

export default defineConfig({
  testDir: 'e2e',
  // One worker (E16): the tests share one stack and one Clerk instance (and, from F2, one rate limit).
  workers: 1,
  fullyParallel: false,
  forbidOnly: Boolean(process.env.CI),
  reporter: process.env.CI ? [['github'], ['html', { open: 'never' }]] : 'list',
  use: {
    baseURL: 'http://localhost:8080',
    // A failed test keeps its evidence; CI uploads these folders (E16).
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    video: 'retain-on-failure',
  },
  projects: [
    // Makes the Show and the Buyer, signs the Buyer in and saves it; `cleanup` removes the Show when every project is done.
    { name: 'setup', testMatch: /setup\.ts$/, teardown: 'cleanup' },
    { name: 'cleanup', testMatch: /cleanup\.ts$/ },
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'], ...signedIn },
      dependencies: ['setup'],
      testMatch: /\.spec\.ts$/,
      testIgnore: /visual\.spec\.ts$/,
    },
    ...(allBrowsers
      ? [
          {
            name: 'firefox',
            use: { ...devices['Desktop Firefox'], ...signedIn },
            dependencies: ['setup'],
            testMatch: /\.spec\.ts$/,
            testIgnore: /visual\.spec\.ts$/,
          },
          {
            name: 'webkit',
            use: { ...devices['Desktop Safari'], ...signedIn },
            dependencies: ['setup'],
            testMatch: /\.spec\.ts$/,
            testIgnore: /visual\.spec\.ts$/,
          },
        ]
      : []),
    // `/dev/components` is in a development build only, so this project looks at the Vite dev server (the `web` service),
    // not at the built frontend; the pages that are in the build say so with `test.use`. Its baselines are made on Linux in CI (`.github/workflows/frontend.yml`).
    {
      name: 'visual',
      use: { ...devices['Desktop Chrome'], baseURL: 'http://localhost:5173' },
      dependencies: ['setup'],
      testMatch: /visual\.spec\.ts$/,
    },
  ],
})
