# Frontend notes: what broke, and how the tools really behave

Problems met while building the frontend, by topic: the symptom, the cause and the fix, with the library version where
it matters. Decisions with a trade-off are in the [ADRs](../adr/README.md); the page's look is in
[frontend/DESIGN.md](../../frontend/DESIGN.md).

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
(affected: 4.0.0 to 4.3.1) through `@hey-api/json-schema-ref-parser`. A scoped override to 4.3.2 (in `codegen/package.json`) clears them; check with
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
shows its loading screen with that same title. Both are `Nigazh`, so the tab never shows a leftover. A failed load goes to an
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

**After a password sign-in, the page landed on `/shows`, not the page that sent the person to sign-in** (Clerk 6.50,
`<SignIn routing="path">`). Clerk moves to its password step, `/sign-in/factor-one`, and carries only its own
`redirect_url` parameter there; our `redirect` was dropped, so the step read no wanted page and went to `/`. Fix: the
guard, the 401 sign-out and the error screen write `redirect_url`, and the sign-in page still checks it before handing
it to `forceRedirectUrl`.

**`role="status"` on a `div` fails Oxlint** (`jsx-a11y/prefer-tag-over-role`): use `<output>` for a status region.

## Error pages, crashes and Sentry

**Clerk's `getToken()` throws when Clerk cannot be reached; it no longer returns `null`.** Since Clerk Core 3 it retries for
about 15 seconds and then throws `ClerkOfflineError` (`@clerk/react/errors`, `ClerkOfflineError.is(error)`), so `null` always
means "signed out". The API client's `auth` callback lets it through, and the error screen shows "sign-in is unavailable,
trying again". `navigator.onLine` is not a good signal (some VPNs leave it `false`, clerk/javascript #10264).

**When Clerk's script fails to load, `isLoaded` stays `false` for ever.** A page that waits for `isLoaded` shows its loading
screen without end. Clerk's `status` (`loading`, `ready`, `degraded`, `error`, with a `status` event; `<ClerkFailed>` reads the
same) tells the two apart; `AppRouter` shows the unavailable page on `error`.

**Waiting for Clerk before rendering any page is slow on a first visit.** Clerk's script, its UI script and two API calls
come one after another, then the page's own code: the sign-in heading painted at 2.0 s on a fast connection and 4.7 s at
the 75th percentile for real desktop visitors (Faro). The router now renders at once, and only the signed-in guard awaits
Clerk's answer.

**`Sentry.init` returns nothing and sends nothing when the DSN does not parse, and the test only sees an empty result.**
Sentry's DSN parser takes `\w` only in the public key, so `https://public-example@host/1` (a hyphen) is "Invalid Sentry Dsn"
and the transport is disabled; the log line is hidden unless `debug: true`. Use a key such as `publicexample`.

**`Sentry.reactErrorHandler()` replaces React's own console logging.** A `createRoot` hook takes the place of the default one,
so a developer would see nothing in the console. `startSentry` returns the three hooks only in production, where Sentry is
on, and `{}` everywhere else.

**Reporting a crash twice is not possible, so the router needs no `onCatch`.** `createRoot`'s `onCaughtError` already gets
every error a React boundary catches, the router's included. Adding the router's `defaultOnCatch` as well changed nothing in
a test, also with Sentry's `Dedupe` integration removed: Sentry marks an error object it has captured and ignores it the second
time. The hooks alone are the smaller design.

**A test of an uncaught render error must not run inside React's `act`.** Inside `act` React hands the error back to the test
instead of calling `onUncaughtError`, so the hook under test never runs. Set `IS_REACT_ACT_ENVIRONMENT` to `false` for such a
test (`Reflect.set(globalThis, 'IS_REACT_ACT_ENVIRONMENT', false)`), mount with a plain `createRoot`, and wait for the report.

**`userEvent.setup()` puts its own clipboard on the page.** A spy on `navigator.clipboard.writeText` made before `setup()` is
replaced by it; make the spy after. To test a page with no clipboard, define `navigator.clipboard` as `undefined` after
`setup()` and delete that own property afterwards.

**A link that looks like a button must stay a link.** Base UI's `Button` rendered as an `<a>` (`render={<Link />}`) gets
`role="button"`, so a screen reader announces a button that navigates. Give the `Link` `className={buttonVariants()}`.

**An address that matches no route does not make a match with status `notFound`.** The match keeps status `success` and carries
`_notFound: true` (typed in router-core's `Matches.d.ts`). A tab title chosen in the root's `head` has to look at both.

**`vite:preloadError` must be cancelled only when the page is about to reload.** Once cancelled, Vite lets the failed import
resolve to nothing and React then reports a `TypeError` about it instead of the real error. When storage is blocked there is no
time to compare with, so the handler does not reload at all: a file that is really missing would reload for ever.

**`is-network-error` is how a `TypeError` from `fetch` is told from a bug that is also a `TypeError`.** Chrome says "Failed to
fetch", Firefox "NetworkError when attempting to fetch resource.", Safari "Load failed" (no stack) or "The Internet connection
appears to be offline."; a bug says `x is not a function`. Treating every `TypeError` as offline sent bugs to the wrong screen
and kept them out of Sentry.

**An error page that waits for a read shows 3 seconds late in a test.** The app's query client tries a failed read twice more
(after 1 s and 2 s). A test that is about the page sets `retry: false` on its own client; one that is about the retries keeps it.

## Site basics

**`%VITE_SITE_URL%` in `index.html` is left as that text when the setting does not exist.** Vite does not fail on an unknown
name (its docs: "it will be ignored and not replaced"). The settings check (`env.ts`) is what stops a build without the
address, and a test reads the built page and fails on any `%VITE_` left. That test calls Vite's own `build()` with
`configFile: false`, `write: false`, a temporary folder holding a copy of `index.html` and an empty entry, and
`vi.stubEnv` for the setting; it runs in node in well under a second, so no real build is needed to see what a crawler gets.

**A Zod 4 `.refine()` still runs after `.url()` has failed.** With `new URL(value)` inside the refine, a value that is not an
address threw `Invalid URL` instead of giving the setting's message. Guard with `URL.canParse(value)` first.

**The dev image had no `public/` folder.** The Dockerfile copied `index.html`, the configs and `src/` only, so the `web`
service answered `/robots.txt`, `/og-image.png` and the favicons with the app's own page. It copies `public/` now.

**A link preview needs the Open Graph image to be allowed in `robots.txt` too.** Facebook's crawler obeys `robots.txt` for the
image (a Stack Overflow answer: an `og:image` in a folder disallowed by `robots.txt` fails with "could not be processed as an
image"). So `robots.txt` allows `/og-image.png` next to `/sign-in`.

**Clerk's sign-in card shows the application name from Clerk's dashboard** (Configure, Application name), not from
code. Each Clerk instance has its own, so set it in development and production alike.

## Production builds and Sentry (Vite 8, `@sentry/bundler-plugins`)

**Every frame in Sentry names the wrong code, one line too high, though the upload says "Successfully uploaded source
maps".** Seen once: a crash thrown from `src/start.tsx` showed up as `@sentry/core/.../eventFilters.js:103`. Cause: the
plugin puts a debug ID snippet into each chunk, and Vite 8's minifier rewrites its two ids in backticks. The `sentry` tool
the plugin uploads with (0.49.0) only recognises quotes, so it adds a second snippet to its upload copy and a leading `;` to
that copy's map. The file the browser runs has no such line, so Sentry looks up the line above. Nothing fails in the build;
only a real crash read back from Sentry shows it (getsentry/sentry-javascript #26658; getsentry/toolkit #2248, #2449).
Fix: `sentry` 0.50.0 (published 18 Nov 2026), but `.npmrc`'s 7-day wait holds it back until 25 Nov and the plugin's own
range (`^0.49.0`) blocks it anyway. Until then `vite.config.ts` has a small plugin (`quoteSentryDebugIds`) that puts quotes back
around the two ids after minifying, one character for one character, so no map position moves. Then it is deleted: add an
`overrides` entry for `sentry` at 0.50.0, remove the plugin, and run the crash proof again.

**How to prove source maps work.** A green upload proves nothing. Serve the production build, make it throw (for example a
page whose `index.html` has no `#root`, so `src/start.tsx` throws after Sentry started), then read the event back through
Sentry's API (`/api/0/projects/<org>/<project>/events/?full=true`): the frames must name `src/` files and the exact source line.

**`manifest: true` writes into the build folder, and Vite refuses a path outside it.** The manifest names every source file,
so CI moves it out right after each build and `scripts/check-build.sh` fails if a `.vite` folder is still in a build.

**gitleaks reads Clerk's publishable key in the bundle as a secret** (`generic-api-key`, three times per build). The key is
public by design, so `frontend/.gitleaks-built-files.toml` allows the `pk_test_` / `pk_live_` shape only; a runtime-made secret
in a built file still fails the step.

## The Show list, Nginx edge and browser tests

**Every field of the generated client was `unknown`.** `ResponseModel`'s `field_serializer("*", mode="wrap")` was annotated
`-> Any`. FastAPI builds the OpenAPI document from Pydantic's serialization schema, and a return annotation on a serializer
replaces the field's own schema, so every response field had no type and Hey API wrote `unknown`. The earlier route checks
looked at routes, not fields. Fix: leave the serializer's return unannotated (pydantic #10227, the maintainers' advice;
FastAPI #10661; Prefect #19616). `test_openapi_export.py` now fails when any schema field has no type. oasdiff then reports
the 22 nullable fields as "any-of added" against the old document; that push carried an `--err-ignore` file, removed after.

**A `location` with any `add_header` drops every `add_header` of the level above.** So `compose/edge/nginx.conf` sets none at
`server` level: the page headers are one snippet (`headers.conf`) included in each page and file location, and `/api/` has none,
so the backend's own headers pass through. Header lines that must also reach an error answer have `always`; `Cache-Control`
has none, so a 404 is never kept for a year. `/api/` and `/assets/` are `^~` locations: a regex location (the page rewrite)
would otherwise catch `/api/v1/nope`, which has no dot, and answer it with the page.

**Zod 4 makes a CSP violation on every page load.** It builds each object schema's fast parser by first trying
`new Function('')`; a policy without `unsafe-eval` reports the caught try as `securitypolicyviolation`. Production would send
those reports to Sentry. `z.config({ jitless: true })` skips the try (Zod's own source says why), and it must run before the
first schema is built, so `src/lib/zod-jitless.ts` is the first import of `main.tsx`. The Playwright test listens for the
event in every engine; the page's own checks never see it.

**TanStack Query raises `staleTime` to at least 1 second for `useSuspenseQuery`.** A test of "kept a minute" with
`staleTime: 0` as the break passed, because a read only repeats after the second. The test moves `Date` (only `Date`, so
MSW and the router keep running) to 59 and 61 seconds.

**Clerk's development instance draws an orange "Development mode" strip under the sign-in form** (`.cl-footer`, contrast
2.05). axe on `/sign-in` excludes it; a production instance has none.

**`clerk.signIn({ emailAddress })` needs the user to exist** and `CLERK_SECRET_KEY` in the test's environment. The setup project
makes the `+clerk_test` Buyer through Clerk's Backend API when missing. `.env` names the secret `CONCERT_ACCOUNTS_CLERK_SECRET_KEY`,
so `playwright.config.ts` copies it to the name Clerk's helpers read.

**The test Show is SQL.** The API way needs an approved Organizer and an Admin, whose sign-ins come in F2 and F4. `e2e/fixture.ts`
inserts one Venue, Organizer account and Show with fixed IDs through `docker compose exec postgres psql`, and removes them in
the teardown project (and before inserting, so a crashed run leaves nothing). It starts in 2099, so it is last in the
soonest-first list: the database must hold fewer than 20 other Shows.

**Visual baselines are Linux images made by CI.** A manual run of `frontend.yml` with `update_visual_baselines` makes them in
the pinned Playwright image and uploads them as the `visual-baselines` artifact; they are downloaded and committed under
`frontend/e2e/visual.spec.ts-snapshots/`. An image made on a development machine never matches. `/dev/components` exists only in a development build, so
that project looks at the `web` dev server, not at the built frontend.

## Grafana Faro in the browser

- **The collector's CORS list must name every header the SDK sends**: `Content-Type`, `X-Faro-Session-Id` and
  `Idempotency-Key` (`faro-web-sdk` 2.14.0 adds the last to every post). With one missing, the preflight is refused
  and only what leaves with a closing or reloading page arrives, so data still shows up and the fault is easy to miss.
  `curl` sends no preflight and tests with a stand-in `fetch` check none: only a real browser against the real
  collector shows it. Read the answers (`202`), not the number of requests.
- The SDK's `getWebInstrumentations()` also records clicks, the console and file addresses. The app lists the four
  instrumentations it wants.
- Every address in an item is cleaned in one place, `beforeSend`: the page becomes its route, and queries, IDs and
  emails leave every string. Stack frames fall back to the page's address, so cleaning `meta.page` alone is not enough.
- `ignoreUrls` keeps tracing to our own `/api/`: without it Clerk's calls (its session IDs are in the path) would be
  traced.
- Faro patches `window.fetch` when it starts, and Hey API reads `fetch` before its request interceptors run. The
  client's `fetch` option waits for Faro and then reads `window.fetch`.
- The fetch spans use the newer names: `url.full`, `http.response.status_code`. In Loki they are
  `event_data_url_full` and so on, under `service_name="browser"`.
- The receiver turns each item into one logfmt line (`kind=measurement`, `exception` or `event`).
- A page that is reloaded within about 1.5 s of an answer loses that call's span (batching delays of the SDK).
- SDK size, brotli: 34 kB without tracing, 58 kB with it. First-page paint was the same with and without it (middle of
  7 runs: 772 ms and 760 ms on the test edge).
- Vite wraps every `import()` in its preload helper, which fires `vite:preloadError`: a blocked or dropped optional
  chunk reached the reload-on-missing-chunk handler and reloaded the page. The handler is attached after Faro's
  download ends.
- The browser's spans share the traces pipeline with the app's: a tail-sampling rule written for the API's spans
  ("429 and no route") also matched them. It now reads `span.kind == SPAN_KIND_SERVER`.

## Show list, Show page and the build

- **A new page can change how the build splits files, and so the order code runs in.** With the Show page added,
  shared files left the entry, Zod ran before `lib/zod-jitless` and the page's policy reported `script-src eval`. Zod
  and the setting now share one chunk (`vite.config.ts`). `npm run check` does not see this; `e2e/edge.spec.ts` on the
  built site does.
- **The same split costs size**: smaller files compress worse. The first page went from 209.76 to 218.64 kB of its
  220 kB budget. `npx size-limit` on a production build shows it.
- **Same-route search changes**: the Show list's loader does not wait, so the page keeps its search box and draws its
  own skeleton.
- **The server keeps a Show list without a search text for a minute.** A browser test that inserts a Show by SQL and
  looks for it must search by text.
- **Chromium hides a failed cross-origin picture behind `ERR_BLOCKED_BY_ORB`** (a 404 answered with XML): no response
  event arrives. A test of the page policy listens for `securitypolicyviolation`.

## Organizer Shows and the first page's size

- Symptom: the first page went over its 220 kB budget by 21 kB after two Organizer pages were added. Cause: TanStack
  Router splits a route's `component` and `errorComponent` out, but not its `pendingComponent`, so a skeleton exported
  from the page's file carried that page and its dialog. Fix: skeletons in their own file.
- Symptom: still 3.5 kB over with only 2 kB of new code. Cause: each new page made the bundler cut the shared code into
  more small files (16 became 25), and small files compress worse. Fix: a Rolldown `codeSplitting` group with the
  `$initial` tag, below Zod's group in priority; 212.5 kB.
- Vitest: the first run after a new dependency import can fail every test with "Invalid hook call" (Vite bundles it
  mid-run). A run from an empty `node_modules/.vite/vitest` passed, so CI is not affected.
- A native date input reports a whole, valid date after each digit of the year (0002, 0020, 0202), so a filter applied
  on every change searches for those years. Fix: ignore dates before 2000.

## Phosphor ships every weight of an icon
Each `@phosphor-icons/react` icon module (2.1.10) holds its drawing in all six weights and picks one when it renders,
so a bundler cannot drop the unused ones (phosphor-icons/react#148, open). The app draws only `regular` and `fill`.
A build-time transform in `vite.config.ts` (`keepIconWeights`, the approach reactive-resume uses) cuts the other four
and fails the build if Phosphor's file layout changes. On 8 Dec the first page measured 250.16 kB in CI against its
250 kB budget; locally the transform took it from 248.26 to 242.72 kB brotli. The 28 icons in the build keep exactly
their `regular` and `fill` entries. A new weight must be added to `keptWeights`, or that icon renders empty.

## Cross-origin headers and Razorpay Checkout

**Razorpay's bank window stays blank under `Cross-Origin-Opener-Policy: same-origin`.** For Netbanking, Checkout opens
a window from its frame and then steers it to the bank page through the handle it got back. With `same-origin` the
window lands in a new browsing context group: `window.opener` is `null`, Checkout loses the handle, the window stays on
`about:blank` and the payment never ends (Chromium, Playwright, a test-mode payment, Dec 2026). `same-origin-allow-popups`
keeps the handle for a window that sends no COOP header of its own, which is what Razorpay's pages do, and the payment
completes. A site that opens ours still gets no handle on our window.

**Both `Cross-Origin-Embedder-Policy` values block Checkout.** `require-corp` refuses `checkout.js` itself
(`ERR_BLOCKED_BY_RESPONSE.NotSameOriginAfterDefaultedToSameOriginByCoep`: it sends no `Cross-Origin-Resource-Policy`
header). `credentialless` lets the script load but refuses Checkout's frame (`ERR_BLOCKED_BY_RESPONSE`): a frame inside a
COEP page must send COEP itself, and Razorpay's does not. The `credentialless` attribute on an iframe would lift that,
but Checkout makes its own frame. So the pages send no COEP; nothing here needs cross-origin isolation.

**Clerk's Google sign-in is a redirect here, so COOP does not touch it.** `oauthFlow` defaults to `auto`, which picks the
popup only when the page runs inside an iframe or on a known third-party-cookie host; our pages forbid framing.
