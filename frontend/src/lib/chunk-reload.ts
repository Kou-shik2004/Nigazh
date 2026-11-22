import { z } from 'zod'

// After a deploy, a tab that was open before it asks for a file the new build removed (frontend design 7, E8). Vite then
// fires `vite:preloadError`; one reload picks up the new `index.html`. The router has already put the wanted address in
// the bar, so the reload opens that page. Medusa's admin does the same (`reload-on-preload-error.ts`).

// A file that is really missing fails again after every reload, so a reload is allowed at most every 10 seconds (E8).
const COOLDOWN_MS = 10_000
// Per tab: `sessionStorage` is not shared, and a reload keeps it.
const STORAGE_KEY = 'chunk-reload-at'

// The time of the last reload as it is stored: whole milliseconds. Anything else was not written by this code.
const storedTime = z.string().regex(/^\d+$/).transform(Number)

export function shouldReload(state: {
  now: number
  lastReload: number | null
  navigating: boolean
}): boolean {
  // A hover on a link preloads its code too. Reloading then would throw away the page the person is on (E8).
  if (!state.navigating) return false
  return state.lastReload === null || state.now - state.lastReload >= COOLDOWN_MS
}

// Returns the function that removes the listener.
export function reloadOnStaleChunk(options: {
  isNavigating: () => boolean
  reload: () => void
}): () => void {
  function onPreloadError(event: Event) {
    try {
      const stored = storedTime.safeParse(sessionStorage.getItem(STORAGE_KEY) ?? undefined)
      const now = Date.now()
      if (
        !shouldReload({
          now,
          lastReload: stored.success ? stored.data : null,
          navigating: options.isNavigating(),
        })
      ) {
        return
      }
      sessionStorage.setItem(STORAGE_KEY, String(now))
    } catch {
      // Storage is blocked (a private mode, a full disk). With no stored time nothing stops a loop, so no reload: the
      // error goes to the boundary, which is what a person sees without this handler.
      return
    }
    // Only when a reload follows: once cancelled, Vite lets the import resolve to nothing and React then reports a
    // confusing `TypeError` instead of the real error.
    event.preventDefault()
    options.reload()
  }
  window.addEventListener('vite:preloadError', onPreloadError)
  return () => window.removeEventListener('vite:preloadError', onPreloadError)
}
