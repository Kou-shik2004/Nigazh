import { client } from '@/client/client.gen'

// The one place the generated client is configured; nowhere else sets a base URL or headers (react.md, API client).
export function configureApi(): void {
  client.setConfig({
    // Empty on purpose: every call is `/api/v1/...` on the page's own origin (D18). The Vite dev server proxies `/api`,
    // and the same relative paths work behind CloudFront and Nginx. It also overrides a `servers` entry, should the
    // OpenAPI document ever get one.
    baseUrl: '',
    // The generated query options already pass it; this makes a direct SDK call throw too (the 401 retry of 04-06).
    throwOnError: true,
  })
}
