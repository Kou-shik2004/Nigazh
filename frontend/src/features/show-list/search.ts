import { z } from 'zod'

import { showsBrowseShowsOptions } from '@/client/@tanstack/react-query.gen'

// What `/shows` keeps in its URL (frontend design 2), under the API's own names. Each value falls back to nothing on its
// own (standard 11, F9), so a bad link shows the plain list. The router reads `?text=1975` as a number, hence the
// preprocess. The limits are the API's (`zShowsBrowseShowsQuery`).
const words = z.preprocess(
  (value) => (typeof value === 'number' ? String(value) : value),
  z.string().min(1).max(100).optional(),
)

export const showSearch = z.object({
  text: words.catch(undefined),
  city: words.catch(undefined),
  dateFrom: z.iso.date().optional().catch(undefined),
  dateTo: z.iso.date().optional().catch(undefined),
  page: z.int().min(2).max(1_000_000).optional().catch(undefined),
})

export type ShowSearch = z.output<typeof showSearch>

// Under 3 letters there is nothing to match on, so only the filters apply (3.15).
const MIN_LETTERS = 3

// Characters as the server counts them (code points), so an emoji is one and not two.
export function letterCount(text: string): number {
  return Array.from(text).length
}

export function tooShort(text: string): boolean {
  const count = letterCount(text.trim())
  return count > 0 && count < MIN_LETTERS
}

export function endsBeforeStart({ dateFrom, dateTo }: ShowSearch): boolean {
  return Boolean(dateFrom && dateTo && dateTo < dateFrom)
}

// One query key for each search, so an older, slower answer lands in its own key and is never shown over a newer one
// (3.15). Kept a minute (frontend design 3, "How fresh each query must be").
export function showListOptions({ text, city, dateFrom, dateTo, page }: ShowSearch) {
  const searched = text && !tooShort(text) ? text.trim() || undefined : undefined
  return {
    ...showsBrowseShowsOptions({
      query: { page, text: searched, city, dateFrom, dateTo },
    }),
    staleTime: 60_000,
  }
}
