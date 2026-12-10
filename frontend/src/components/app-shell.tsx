import { useClerk } from '@clerk/react'
import { SignOutIcon } from '@phosphor-icons/react/dist/csr/SignOut'
import { useQuery } from '@tanstack/react-query'
import { Link, useMatches } from '@tanstack/react-router'

import { ThemeSwitch } from '@/components/theme-switch'
import { Button, buttonVariants } from '@/components/ui/button'
import { meOptions } from '@/lib/me'
import { strings } from '@/strings'

// What the app's name is set in, a link home: the name beside four small lit seats.
const brandClass = 'inline-flex min-h-11 items-center gap-sm rounded-sm type-headline-md'

function Brand() {
  return (
    <>
      <span aria-hidden="true" className="grid grid-cols-2 gap-0.5">
        <span className="size-2 rounded-xs bg-primary" />
        <span className="size-2 rounded-xs bg-primary" />
        <span className="size-2 rounded-xs border border-border-input" />
        <span className="size-2 rounded-xs bg-primary" />
      </span>
      {strings.appName}
    </>
  )
}

// A link to one of the two public notices. The frame is given one, because a link inside the router needs the router
// and the page outside it does not have one.
type NoticeLink = (props: {
  to: '/privacy' | '/terms'
  className: string
  children: React.ReactNode
}) => React.ReactNode

// What the notice links are set in; a pill-sized hit area (24 px at the least, WCAG 2.5.8).
const noticeClass =
  'inline-flex min-h-11 items-center type-label-lg text-muted-foreground underline-offset-4 hover:text-foreground hover:underline'

// The frame of every page: skip link, header, main area, footer with the links to the privacy notice, the terms and
// the contact address (E11, V1.1 17). The name in the header and the notice links are given, because a link needs
// the router.
function AppFrame({
  brand,
  nav,
  action,
  noticeLink: Notice,
  children,
}: {
  brand: React.ReactNode
  nav?: React.ReactNode
  // Beside the theme switch, at the end of the header.
  action?: React.ReactNode
  noticeLink: NoticeLink
  children: React.ReactNode
}) {
  return (
    <>
      {/* The header and the main area fill the first screen, so the footer always starts below it: a page still
          loading never shows the footer, which would then be pushed off as the page fills (CLS, frontend design 9;
          V1.1 22, Koushik, 10 Dec). A short page has its footer one scroll away. */}
      <div className="flex min-h-dvh flex-col">
        <a
          href="#main"
          className="sr-only rounded-full bg-primary type-label-lg text-primary-foreground focus:not-sr-only focus:fixed focus:top-lg focus:left-lg focus:z-50 focus:inline-flex focus:h-11 focus:items-center focus:px-4.5"
        >
          {strings.skipToMain}
        </a>
        <header className="border-b border-border">
          {/* On a phone the links take a second row under the name and the theme switch. */}
          <div className="mx-auto flex w-full max-w-page flex-wrap items-center gap-x-md px-lg py-sm lg:px-xl">
            {brand}
            <div className={`ml-auto flex items-center lg:order-last ${nav ? 'lg:ml-0' : ''}`}>
              {action}
              <ThemeSwitch />
            </div>
            {nav && <div className="w-full lg:ml-auto lg:w-auto">{nav}</div>}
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
      </div>
      <footer className="mt-3xl border-t border-border">
        <div className="mx-auto flex w-full max-w-page flex-wrap items-center justify-between gap-x-xl gap-y-sm px-lg py-lg lg:px-xl">
          <p className="type-body-sm text-muted-foreground">{strings.footerNote}</p>
          <nav aria-label={strings.footerNoticesLabel} className="flex flex-wrap gap-x-xl">
            <Notice to="/privacy" className={noticeClass}>
              {strings.pages.privacy}
            </Notice>
            <Notice to="/terms" className={noticeClass}>
              {strings.pages.terms}
            </Notice>
            <a href={`mailto:${strings.contactEmail}`} className={noticeClass}>
              {strings.contactEmail}
            </a>
          </nav>
        </div>
      </footer>
    </>
  )
}

// The header's links: quiet pills, the page one is on filled.
const navClass = `${buttonVariants({ variant: 'ghost', size: 'nav' })} aria-[current=page]:bg-surface-raised aria-[current=page]:text-foreground`

// A signed-in person's pages, by role. After sign-out the cache is emptied by the session listener (`lib/api.ts`).
function SessionNav() {
  const { data: me } = useQuery(meOptions())
  return (
    <nav aria-label={strings.header.nav} className="-mx-md flex flex-wrap items-center lg:mx-0">
      <Link to="/shows" className={navClass}>
        {strings.header.shows}
      </Link>
      {/* Only a Buyer has Bookings, and only a Buyer can become an Organizer (3.23: one role per account). */}
      {me?.role === 'buyer' && (
        <>
          <Link to="/bookings" className={navClass}>
            {strings.header.myTickets}
          </Link>
          <Link to="/organizer/apply" className={navClass}>
            {strings.header.sellTickets}
          </Link>
        </>
      )}
      {me?.role === 'organizer' && (
        <Link to="/organizer/shows" className={navClass}>
          {strings.header.myShows}
        </Link>
      )}
      {me?.role === 'admin' && (
        <Link to="/admin" className={navClass}>
          {strings.header.admin}
        </Link>
      )}
      <Link to="/account/$" params={{ _splat: '' }} className={navClass}>
        {strings.header.account}
      </Link>
    </nav>
  )
}

// An icon on a phone, where the header has no room for the words; the name is always there for a screen reader.
function SignOut() {
  const clerk = useClerk()
  return (
    <Button variant="ghost" onClick={() => void clerk.signOut({ redirectUrl: '/sign-in' })}>
      <SignOutIcon className="size-5 lg:hidden" aria-hidden="true" />
      <span className="sr-only lg:not-sr-only">{strings.header.signOut}</span>
    </Button>
  )
}

// On a phone the account links take their own row (`AppFrame`). A page under `_authed` is shown only to a signed-in
// person, so while Clerk has not answered the row's place is held empty there, or the page would drop by it when the
// links come (CLS 0.05, V1.1 22). A wide screen has the links in the first row and needs nothing.
function NavPlaceholder() {
  return <div aria-hidden="true" className="h-11 lg:hidden" />
}

// The frame inside the router.
// `signedIn` is unknown until Clerk has answered: then neither the account links nor the signed-out ones show.
export function AppShell({
  signedIn,
  children,
}: {
  signedIn: boolean | undefined
  children: React.ReactNode
}) {
  const signedInPage = useMatches({
    select: (matches) => matches.some((match) => match.routeId === '/_authed'),
  })
  return (
    <AppFrame
      brand={
        <Link to="/" className={brandClass}>
          <Brand />
        </Link>
      }
      nav={signedIn ? <SessionNav /> : signedIn === undefined && signedInPage && <NavPlaceholder />}
      action={
        signedIn === undefined ? null : signedIn ? (
          <SignOut />
        ) : (
          <Link to="/organizer/sign-up/$" params={{ _splat: '' }} className={navClass}>
            {strings.header.sellTickets}
          </Link>
        )
      }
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
          <Brand />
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
