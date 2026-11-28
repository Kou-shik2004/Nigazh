import { Link } from '@tanstack/react-router'

import { strings } from '@/strings'

const noticeClass = 'text-primary underline underline-offset-4'

// Under the sign-in and sign-up forms. The notices are also in the footer; here they sit where the person is about to
// accept them (E11).
export function AcceptNotices() {
  return (
    <p className="type-body-sm text-muted-foreground">
      {strings.signInNotices.before}{' '}
      <Link to="/terms" className={noticeClass}>
        {strings.pages.terms}
      </Link>{' '}
      {strings.signInNotices.between}{' '}
      <Link to="/privacy" className={noticeClass}>
        {strings.pages.privacy}
      </Link>
      .
    </p>
  )
}
