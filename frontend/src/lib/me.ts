import { accountsReadMeOptions } from '@/client/@tanstack/react-query.gen'

// `GET /me` (frontend design 3, "How fresh each query must be"): read once and kept until sign-out, which empties the
// cache; a profile change invalidates it. The guard and every page that reads the account use these same options.
export function meOptions() {
  return { ...accountsReadMeOptions(), staleTime: Infinity }
}
