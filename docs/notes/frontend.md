# Frontend notes: what broke, and how the tools really behave

One entry per problem met while building, newest last: the symptom, the cause, the fix. Written so a stranger can use it.
Decisions with a trade-off are in `docs/adr/`.

## Browser tests (Vitest browser mode, Playwright)

**"Invalid hook call" or `Cannot read properties of null (reading 'useRef')` in a test that renders a component.** Vite
found a new dependency in the middle of the run, bundled it again and reloaded the page, which then held two copies of
React. Fix: `optimizeDeps.entries: ['src/**/*.browser.test.tsx']` in the browser project, so Vite scans the tests first;
delete `node_modules/.vite` once after adding a dependency if the error stays.

**A hover style is never seen by a test.** Testing Library's `userEvent` sends synthetic events and never sets the CSS
`:hover` state. Use the real pointer from `vitest/browser` (`userEvent.hover`), and read the style with `expect.poll`:
a style read in the first frame of a 120 ms transition is still the start value.

**`page.route` does not hold a request back.** The test setup starts MSW's service worker, and a request the worker
answers never reaches `page.route`. Route on the browser context (`page.context().route`), switch the cache off through
the DevTools protocol (`Network.setCacheDisabled`, or a file an earlier test loaded is served from memory), and remove
the routes with `unrouteAll({ behavior: 'wait' })` or the held requests fail with "Route is already handled".

**A layout-shift test that cannot fail.** Chromium reports `layout-shift` entries to the top frame only, and the tests run
inside an iframe, so a `PerformanceObserver` there always reads 0. Work the score out from the positions of the text
elements before and after (the formula of the Layout Instability spec, with areas added so it is never lower than the
browser's), and prove the test by removing the fallback overrides: it must fail.

**Toasts left over from an earlier test show up as extra tab stops.** Sonner keeps its toasts in a store that outlives a
test, and each toast is focusable. Call `toast.dismiss()` and wait for the toast elements to go before the test ends.

**A testing-library query by figure name finds nothing.** Browsers name a `<figure>` from its `<figcaption>`, but
Testing Library does not. Link them with `aria-labelledby`.

## Styling (Tailwind 4, Base UI, shadcn)

**The focus ring starts as the button's own text colour and fades in.** `transition-colors` includes `outline-color`, and
an element's outline colour is its text colour until it has an outline. Give every element the ring colour as its
outline colour (`* { outline-color: var(--color-ring) }`), so there is nothing to fade from.

**A component's variant renders in the wrong font.** `cn` (tailwind-merge) does not know custom utilities such as
`type-label-md`, so it cannot drop one when a variant adds another, and the later rule in the stylesheet wins. Name the
type style inside each variant and keep it out of the shared base string.

**`shadcn init` writes into a folder named `@/`.** It reads only the root `tsconfig.json` for the `paths` alias. Put the
same `paths` in the root file (the app's own tsconfig can keep its copy).

**Tailwind's default colours, sizes and radii are still available next to the design's tokens.** Empty the namespaces in
a `@theme` block (`--color-*: initial` and the others), so a class outside the design produces no CSS at all.

**The token export has no line heights.** `design.md export` leaves `lineHeight` out in every format. The line heights are
written by hand in the type utilities, and the DESIGN.md lint checks each one against the file.

## Fonts

**The rupee sign is drawn in a different font.** None of Sofia Sans Extra Condensed, Hanken Grotesk and JetBrains Mono has
`U+20B9`; checked by reading the `cmap` table of every shipped Latin and Latin-extended file (a WOFF2 keeps `cmap`
untransformed, so Node's `zlib.brotliDecompressSync` is enough). See `docs/adr/0005-three-self-hosted-fonts-with-measured-fallbacks.md`.

## Packages

**An `overrides` entry in `package.json` does nothing; `npm install` says "up to date" and `npm ls` says "invalid".** The
lock file already holds the nested package. Delete that package's entry from `package-lock.json`, install again, then
check `npm audit` and `npm ls`. (Used for `minimatch` under `shadcn` → `ts-morph`, which `npm audit` flagged.)

**A package used only from CSS (`@import`, `url()`) is reported as unused by knip.** Add `css` to knip's `project` globs
so it follows imports inside CSS files.

**The production build contains the page's code as an unused file.** See `docs/adr/0004-component-page-is-a-code-route-in-development-builds-only.md`.
