# The component page is a code route added only in development builds

`/dev/components` shows every UI component in every state. It must exist while developing and be absent from the
production build. The route is not a file under `src/routes/`; `router.tsx` creates it only when
`import.meta.env.DEV` is true, and the page lives in `src/dev/`. Vite turns that flag into `false` in a production
build, and the route and its page go with it.

## Considered Options

- A file route in `src/routes/` (the usual way): the generated route tree is committed (TanStack's own advice) and holds
  every route, so the path and the page's code would be in the production build.
- A file route that the router plugin ignores in production builds: the committed tree would then change on every
  build, or the tree would stop being committed and the type check would need it generated first.
- A constant exported from another module (`isDevBuild` in `env.ts`): tried first. The route was dropped, but the bundler
  still wrote the page's code to `dist` as an unused file, because a constant from another module does not stop the
  dynamic import from being found. The literal `import.meta.env.DEV` next to the import removes both.

## Consequences

Evidence: a production build searched for five strings of the page (a heading, a button label, the path) finds them in 0
files; with the gate forced to `true` it finds them in 2. The page is not in the typed route tree, so no `<Link>` can
point at it, which is fine for a developer page. The lint rule against `import.meta.env` outside `env.ts` allows
`import.meta.env.DEV` and nothing else. The production-build check belongs in CI (a later step), because a refactor that
moves the literal would bring the page back without a test failing.
