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

## API client generation (Hey API)

**`openapi-ts` stops with `Cannot read properties of undefined (reading 'AnyKeyword')`.** The app uses TypeScript 7, which has
no compiler API; Hey API 0.99 imports it from `typescript`. Run the generator from its own package with TypeScript 6. See
`docs/adr/0006-the-api-client-generator-runs-from-its-own-package.md`.

**An `overrides` entry cannot give one package its own copy of a peer dependency.** `"@hey-api/openapi-ts": { "typescript":
"6.0.3" }` made `npm install` fail with `ELSPROBLEMS`: the peer resolves to the root copy, which the override then marks
invalid. Use a separate package for the tool that needs another version.

**`npm audit` reports three high js-yaml advisories right after installing Hey API 0.99.0.** It depends on js-yaml 4.2.0
(affected: 4.0.0 to 4.3.1) through `@hey-api/json-schema-ref-parser`. A scoped override to 4.3.2 clears them; check with
`npm ls js-yaml` and `npm audit`. Drop the override when Hey API's own range moves past 4.3.1.

**The exported OpenAPI file starts with Docker's build output (`#1 [internal] load local bake definitions`).**
`docker compose run --build` prints build progress on stdout, and the redirect to the file caught it. Hey API still
generated a client, because it reads `#` lines as YAML comments. Build in a separate step (`docker compose build --quiet`)
and parse the file as JSON before it replaces the committed one.

**knip reports every generated export and the Zod file as unused.** The client has one export per API operation, and the
Zod schemas wait for the first form. Turn off knip's `exports`, `types` and `files` checks for `src/client/**` only
(`ignoreIssues`); a dependency is still checked. Tell Hey API not to write a barrel file (`output.entryFile: false`).

**A drift check made of `git diff --exit-code` misses a new generated file.** An untracked file is not a difference. Use
`git status --porcelain` over the generated paths and fail when it prints anything.

**A commit that stages only generated files fails the pre-commit hook.** `oxfmt` exits 2 ("Expected at least one target file")
and `oxlint` exits 1 ("No files found to lint") when every file they are given is in their ignore patterns, and the hook
hands them the staged files as they are. Put the same paths in the hook command's `exclude:`; the command is then skipped
("no files for inspection") and the commit goes through.

## Server state (TanStack Query)

**`retry` gets a `failureCount` that starts at 0.** The library calls `retry(failureCount, error)` with 0 after the first try
has failed, and adds one afterwards (query-core `retryer.ts`). `failureCount < 2` is two retries, three tries in all;
`< 3` is four tries. The default `retryDelay` is `min(1000 * 2 ** failureCount, 30000)`: 1 s, then 2 s.

**A toast shows a moment after `toast.error()`, so a test that expects no toast passes by being early.** Sonner renders it in
React's next pass. Pair every "no toast" test with a test that expects a toast and waits the same time, and check that
the first fails when the handler is changed to always show one.

**A generated mutation's call does not need a `QueryClientProvider` in a test.** `new MutationObserver(queryClient,
options).mutate(...)` runs it with a real `MutationCache`, so the global error handler runs as in the app.

**`useQuery(generatedOptions()).error` is typed `ErrorBody`, not the registered `defaultError`.** Hey API gives every operation
that declares error responses its own error type and falls back to TanStack's `DefaultError` only for operations that
declare none; its typescript plugin can rename those types but not switch them off. The thrown object is our `ApiError`, so
the class `implements ErrorBody`: the compiler then fails if the API's error shape gains a field the class lacks, and a
page that reads `error.action` through the generated type reads something that is there.

## Clerk and the API client

**Hey API runs the `auth` callback only for operations that declare a security scheme.** The exported OpenAPI document must
carry the bearer scheme on each operation (FastAPI does, through `HTTPBearer`), or the generated calls have a `security`
list of zero entries and no token is ever asked for. Check one generated call for `security: [{ scheme: 'bearer', type:
'http' }]`.

**A second try of a request needs a copy made before the first is sent.** A `Request` body is a stream that `fetch` uses up,
and `request.clone()` after that throws. Copy it in a request interceptor (a `WeakMap` from the request to its copy) and send
the copy again from the response interceptor, with `fetch` itself, not through the client: going through the client
again would run the same interceptor and make a third try after a second 401.

**A fake that answers at once hides whether concurrent calls share one.** The shared fresh-token promise is cleared when it
settles, so a fake `getToken` that resolves in the same tick lets each 401 find it already finished and start its own.
Make the fake wait (a promise the test releases once every request has failed); real Clerk calls are network round trips.

**`<SignIn />` in React defaults to hash routing.** For a page at `/sign-in` give it `routing="path" path="/sign-in"`, or
its steps live in the URL's `#`.

**Clerk's own script cannot load in a test, and a real provider with a made-up key tries.** Replace `@clerk/react` at its edge
(`vi.mock` with `vi.hoisted` for what the factory needs) in the few files that mount the provider; the code that talks to
the API stays real, and the sign-in itself is covered by the browser tests against a real Clerk development instance.

## Router and guards

**The router plugin warns about a test file in `src/routes/` on every run.** It reads each file there as a route and says
"does not export a Route". Keep tests outside the folder (`src/guard.browser.test.tsx` next to `router.browser.test.tsx`), or
prefix the name with `-`.

**A page title set in a route's `head` is not there while the guard reads `/me`.** The router has no screen for a pending
`beforeLoad`, so the tab shows the title of `index.html` until the first page sets its own; and while Clerk loads the app
shows its loading screen with that same title. Both are `Rowlight`, so the tab never shows a leftover. A failed load goes to an
error screen whose title comes from the root's `head`, which sees every match and its status.

**An error in a guard's `beforeLoad` is shown by the nearest error component, inside the layout.** With a
`defaultErrorComponent` on the router the screen replaces only the page, so the header and footer stay. An error component that
renders the shell itself shows two headers.

**The generated client throws a plain object until our interceptors are registered.** They live in `lib/api.ts`, which `start()`
imports. A test that builds the router without importing it gets the raw JSON body as the error, `instanceof ApiError` is false,
and the text falls back to the plain one. Call `configureApi()` in such a test.

**`ensureQueryData` never refetches a value that is in the cache, whatever its `staleTime`.** The guard therefore reads `/me`
once even with `staleTime: 0`; the stale time matters for a page that reads it with `useQuery`. Test the options on their own
(`lib/me.browser.test.tsx`), not only through the guard.

**A test user can be signed in with a sign-in token.** `POST /v1/sign_in_tokens` (Backend API, `user_id`, `expires_in_seconds`)
gives a one-time token; opening `/sign-in?__clerk_ticket=<token>` signs the user in through Clerk's own `<SignIn>`, no password
and no email. Delete the user afterwards, and its `account` row (first sign-in makes it).

**`role="status"` on a `div` fails Oxlint** (`jsx-a11y/prefer-tag-over-role`): use `<output>` for a status region.
