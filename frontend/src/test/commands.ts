/// <reference types="@vitest/browser-playwright" />
// (the line above adds `page` and the other Playwright parts to the command context's type)
import type { CDPSession } from 'playwright'
import type { BrowserCommand } from 'vitest/node'

// Browser commands run in Node and drive Playwright, for what a page cannot do to itself: switch the browser's
// "reduce motion" setting, and hold back the network.
// A test calls `commands.emulateReducedMotion(true)` and must call it with `false` after.
export const emulateReducedMotion: BrowserCommand<[boolean]> = async (context, reduce) => {
  await context.page.emulateMedia({ reducedMotion: reduce ? 'reduce' : 'no-preference' })
}

// Font files are held at the network until `releaseFonts`, so the page is drawn in the fallback first, as on a slow
// connection. A test must call `releaseFonts` after, also when it fails. The browser cache is off meanwhile: a font
// an earlier test file already loaded is served from Chromium's memory cache with no request to hold.
// The route is on the browser context, not the page: MSW's service worker (test/setup.ts) answers the page's requests,
// and only a context route sees what a service worker fetches.
let releaseGate: (() => void) | undefined
let devtools: CDPSession | undefined

export const holdFonts: BrowserCommand<[]> = async (context) => {
  devtools = await context.page.context().newCDPSession(context.page)
  await devtools.send('Network.setCacheDisabled', { cacheDisabled: true })
  const gate = new Promise<void>((resolve) => {
    releaseGate = resolve
  })
  await context.page.context().route('**/*.woff2*', async (route) => {
    await gate
    await route.continue()
  })
}

export const releaseFonts: BrowserCommand<[]> = async (context) => {
  releaseGate?.()
  // `wait`: the held requests continue first; removing the route straight away would continue them itself and make
  // the handler's own `continue` fail with "Route is already handled".
  await context.page.context().unrouteAll({ behavior: 'wait' })
  await devtools?.send('Network.setCacheDisabled', { cacheDisabled: false })
  await devtools?.detach()
  devtools = undefined
}

declare module 'vitest/browser' {
  interface BrowserCommands {
    emulateReducedMotion: (reduce: boolean) => Promise<void>
    holdFonts: () => Promise<void>
    releaseFonts: () => Promise<void>
  }
}
