import { useClerk } from '@clerk/react'
import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'

import { Button, buttonVariants } from '@/components/ui/button'
import { meOptions } from '@/lib/me'
import { strings } from '@/strings'

// What the app's name is set in, a link home.
const brandClass = 'inline-flex min-h-11 items-center type-headline-md'

// A link to one of the two public notices. The frame is given one, because a link inside the router needs the router
// and the page outside it does not have one.
type NoticeLink = (props: {
  to: '/privacy' | '/terms'
  className: string
  children: React.ReactNode
}) => React.ReactNode

// What the notice links are set in; a pill-sized hit area (24 px at the least, WCAG 2.5.8).
const noticeClass =
  'inline-flex min-h-11 items-center type-label-lg text-primary underline underline-offset-4'

// The frame of every page: skip link, header, main area, footer. The footer holds the contact email, so help is in
// the same place on every page (WCAG 3.2.6), and the links to the privacy notice and the terms (E11). The name in the
// header and the notice links are given, because a link needs the router.
function AppFrame({
  brand,
  controls,
  noticeLink: Notice,
  children,
}: {
  brand: React.ReactNode
  controls?: React.ReactNode
  noticeLink: NoticeLink
  children: React.ReactNode
}) {
  return (
    <div className="flex min-h-dvh flex-col">
      <a
        href="#main"
        className="sr-only rounded-full bg-primary type-label-md text-primary-foreground focus:not-sr-only focus:fixed focus:top-lg focus:left-lg focus:z-50 focus:inline-flex focus:h-11 focus:items-center focus:px-4.5"
      >
        {strings.skipToMain}
      </a>
      <header className="border-b border-border">
        <div className="mx-auto flex w-full max-w-page flex-wrap items-center justify-between gap-sm px-lg py-xs lg:px-xl">
          {brand}
          {controls}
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
        <div className="mx-auto flex w-full max-w-page flex-col gap-sm px-lg py-md lg:px-xl">
          <p className="type-body-sm text-muted-foreground">
            {strings.footerHelp}
            <a
              href={`mailto:${strings.contactEmail}`}
              className="block py-sm type-label-lg text-primary underline underline-offset-4"
            >
              {strings.contactEmail}
            </a>
          </p>
          <nav aria-label={strings.footerNoticesLabel} className="flex flex-wrap gap-x-xl">
            <Notice to="/privacy" className={noticeClass}>
              {strings.pages.privacy}
            </Notice>
            <Notice to="/terms" className={noticeClass}>
              {strings.pages.terms}
            </Notice>
          </nav>
        </div>
      </footer>
    </div>
  )
}

// A signed-in person's account and sign-out. The cache is emptied by the session listener (`lib/api.ts`).
function SessionControls() {
  const clerk = useClerk()
  // Only a Buyer has Bookings (3.23).
  const { data: me } = useQuery(meOptions())
  return (
    <div className="flex flex-wrap gap-sm">
      {me?.role === 'buyer' && (
        <Link to="/bookings" className={buttonVariants({ variant: 'secondary' })}>
          {strings.header.myTickets}
        </Link>
      )}
      {me?.role === 'admin' && (
        <Link to="/admin" className={buttonVariants({ variant: 'secondary' })}>
          {strings.header.admin}
        </Link>
      )}
      <Link
        to="/account/$"
        params={{ _splat: '' }}
        className={buttonVariants({ variant: 'secondary' })}
      >
        {strings.header.account}
      </Link>
      <Button variant="secondary" onClick={() => void clerk.signOut({ redirectUrl: '/sign-in' })}>
        {strings.header.signOut}
      </Button>
    </div>
  )
}

// The frame inside the router.
export function AppShell({ signedIn, children }: { signedIn: boolean; children: React.ReactNode }) {
  return (
    <AppFrame
      brand={
        <Link to="/" className={brandClass}>
          {strings.appName}
        </Link>
      }
      controls={signedIn && <SessionControls />}
      noticeLink={({ to, className, children }) => (
        <Link to={to} className={className}>
          {children}
        </Link>
      )}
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
      noticeLink={({ to, className, children }) => (
        <a href={to} className={className}>
          {children}
        </a>
      )}
    >
      {children}
    </AppFrame>
  )
}
