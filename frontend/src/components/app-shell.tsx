import { Link } from '@tanstack/react-router'

import { strings } from '@/strings'

// What the app's name is set in, a link home.
const brandClass = 'inline-flex min-h-11 items-center type-headline-md'

// The frame of every page: skip link, header, main area, footer. The footer holds the contact email, so help is in
// the same place on every page (WCAG 3.2.6). The name in the header is given, because a link needs the router.
function AppFrame({ brand, children }: { brand: React.ReactNode; children: React.ReactNode }) {
  return (
    <div className="flex min-h-dvh flex-col">
      <a
        href="#main"
        className="sr-only rounded-full bg-primary type-label-md text-primary-foreground focus:not-sr-only focus:fixed focus:top-lg focus:left-lg focus:z-50 focus:inline-flex focus:h-11 focus:items-center focus:px-4.5"
      >
        {strings.skipToMain}
      </a>
      <header className="border-b border-border">
        <div className="mx-auto flex w-full max-w-page items-center px-lg py-xs lg:px-xl">
          {brand}
        </div>
      </header>
      {/* `main` takes focus when the skip link is used; it is a landmark, not a control, so it draws no ring. */}
      <main
        id="main"
        tabIndex={-1}
        className="mx-auto w-full max-w-page flex-1 px-lg py-xl focus:outline-none lg:px-xl"
      >
        {children}
      </main>
      <footer className="border-t border-border">
        <p className="mx-auto w-full max-w-page px-lg py-md type-body-sm text-muted-foreground lg:px-xl">
          {strings.footerHelp}
          <a
            href={`mailto:${strings.contactEmail}`}
            className="block py-sm type-label-lg text-primary underline underline-offset-4"
          >
            {strings.contactEmail}
          </a>
        </p>
      </footer>
    </div>
  )
}

// The frame inside the router.
export function AppShell({ children }: { children: React.ReactNode }) {
  return (
    <AppFrame
      brand={
        <Link to="/" className={brandClass}>
          {strings.appName}
        </Link>
      }
    >
      {children}
    </AppFrame>
  )
}

// The frame outside the router, for what shows before the router can (Clerk's script failed to load). The same header
// and footer, with a plain link: the whole page loads again from it.
export function StandaloneShell({ children }: { children: React.ReactNode }) {
  return (
    <AppFrame
      brand={
        <a href="/" className={brandClass}>
          {strings.appName}
        </a>
      }
    >
      {children}
    </AppFrame>
  )
}
