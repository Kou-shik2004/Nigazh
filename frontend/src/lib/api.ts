import { client } from '@/client/client.gen'
import { apiErrorFrom } from '@/lib/errors'

// Hey API throws the parsed body of an error answer, or a `TypeError` when the request never got an answer. The error
// interceptor sees both with the response, so it turns the first into an `ApiError` and leaves the second alone.
client.interceptors.error.use((error, response) =>
  response && !response.ok ? apiErrorFrom(response, error) : error,
)

// The server's clock minus the browser's, in milliseconds, from the `Date` header of the last answer (frontend design
// 3, E2). Countdowns add it to the browser's time so they follow the server's (frontend design 6). Hey API runs
// response interceptors for error answers too, so a failing API still keeps it current.
let clockOffset = 0

export function serverClockOffset(): number {
  return clockOffset
}

client.interceptors.response.use((response) => {
  const server = Date.parse(response.headers.get('Date') ?? '')
  // No header, or one that is not a date (`NaN`): the last value stays.
  if (!Number.isNaN(server)) clockOffset = server - Date.now()
  return response
})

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
