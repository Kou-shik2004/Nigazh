import { LockIcon } from '@phosphor-icons/react/dist/csr/Lock'
import { MagnifyingGlassIcon } from '@phosphor-icons/react/dist/csr/MagnifyingGlass'
import { WarningCircleIcon } from '@phosphor-icons/react/dist/csr/WarningCircle'
import { WifiSlashIcon } from '@phosphor-icons/react/dist/csr/WifiSlash'
import { Link, useLocation } from '@tanstack/react-router'

import { FullPageState } from '@/components/full-page-state'
import { RequestId } from '@/components/request-id'
import { Button, buttonVariants } from '@/components/ui/button'
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from '@/components/ui/empty'
import type { Failure } from '@/lib/failure'
import { strings } from '@/strings'

// What a person sees in place of a page that cannot be shown (frontend design 7, E8), one screen for each kind of
// failure. The three full-page states reload by themselves; the others offer what the person can do next.
// `onReload` reloads the page (for a wait the API named); `onTryAgain` loads the same page again.
export function FailureScreen({
  failure,
  onReload,
  onTryAgain,
}: {
  failure: Failure
  onReload: () => void
  onTryAgain: () => void
}) {
  if (
    failure.kind === 'suspended' ||
    failure.kind === 'beingDeleted' ||
    failure.kind === 'backSoon' ||
    failure.kind === 'waking' ||
    failure.kind === 'signInUnavailable'
  ) {
    return <FullPageState failure={failure} onReload={onReload} />
  }
  if (failure.kind === 'other') {
    const { other } = strings.failures
    return (
      <Empty role="alert">
        <EmptyHeader>
          <EmptyMedia variant="error">
            {failure.offline ? <WifiSlashIcon /> : <WarningCircleIcon />}
          </EmptyMedia>
          <EmptyTitle level={1}>{failure.offline ? other.offlineTitle : other.title}</EmptyTitle>
          <EmptyDescription>{failure.message}</EmptyDescription>
        </EmptyHeader>
        <EmptyContent>
          <Button onClick={onTryAgain}>{other.tryAgain}</Button>
        </EmptyContent>
        {failure.requestId !== null && <RequestId id={failure.requestId} />}
      </Empty>
    )
  }
  return <PageNotShown kind={failure.kind} />
}

// The page for an address that is no page (the router's not-found component), without an error to read it from.
export function NotFoundScreen() {
  return <PageNotShown kind="notFound" />
}

// A page the person cannot open: they are signed out, not allowed, or it does not exist. Each has a link on.
function PageNotShown({ kind }: { kind: 'signIn' | 'forbidden' | 'notFound' }) {
  // The page that was wanted, so signing in again brings the person back to it (frontend design 2).
  const wanted = useLocation({ select: (location) => location.href })
  const text = strings.failures[kind]
  return (
    <Empty role="alert">
      <EmptyHeader>
        <EmptyMedia variant="error">
          {kind === 'notFound' ? <MagnifyingGlassIcon /> : <LockIcon />}
        </EmptyMedia>
        <EmptyTitle level={1}>{text.title}</EmptyTitle>
        <EmptyDescription>{text.body}</EmptyDescription>
      </EmptyHeader>
      <EmptyContent>
        {kind === 'signIn' ? (
          <Link
            to="/sign-in/$"
            params={{ _splat: '' }}
            search={{ redirect_url: wanted }}
            className={buttonVariants()}
          >
            {strings.failures.signIn.action}
          </Link>
        ) : (
          <Link to="/" className={buttonVariants()}>
            {strings.failures[kind].action}
          </Link>
        )}
      </EmptyContent>
    </Empty>
  )
}
