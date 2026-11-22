import { defineConfig } from '@hey-api/openapi-ts'

// The client is generated from the backend's OpenAPI document and never edited (frontend design 3, E3). The document is
// exported from the backend image by `task client`, because the docs routes are hidden in production.
//
// This runs from its own package (`frontend/codegen/`, its own lock file) and not from the app's: Hey API uses the
// TypeScript compiler API, which TypeScript 7 does not have yet (hey-api/hey-api#4235; the fix is only in its unreleased
// `next` build). The app keeps TypeScript 7; this package holds TypeScript 6 for the generator alone. `@hey-api/openapi-ts`
// is pinned to an exact version: its minor releases break (read its migration notes before an upgrade).
export default defineConfig({
  input: '../openapi.json',
  // No barrel file (react.md: import from the file that holds the thing).
  output: { path: '../src/client', entryFile: false },
  plugins: [
    '@hey-api/client-fetch',
    '@hey-api/typescript',
    '@hey-api/sdk',
    // `queryOptions`, `mutationOptions` and the key functions: the only way a page reads or changes data.
    '@tanstack/react-query',
    // The server's limits as Zod schemas for the forms' request types (frontend design 4).
    { name: 'zod', requests: true },
  ],
})
