import { Link } from '@tanstack/react-router'

import { buttonVariants } from '@/components/ui/button'
import { strings } from '@/strings'

const tab = `${buttonVariants({ variant: 'ghost' })} flex-1 aria-[current=page]:bg-surface-raised aria-[current=page]:text-foreground`

// Above the sign-up form: someone who sells tickets says so before making the account, with Google too. Each choice
// is its own page, so the form below already goes where that person is headed.
export function AccountKind() {
  return (
    <nav
      aria-label={strings.organizerSignUp.choose}
      className="flex w-full max-w-96 rounded-full border border-border bg-surface p-xs"
    >
      <Link to="/sign-up/$" params={{ _splat: '' }} className={tab}>
        {strings.organizerSignUp.book}
      </Link>
      <Link to="/organizer/sign-up/$" params={{ _splat: '' }} className={tab}>
        {strings.organizerSignUp.sell}
      </Link>
    </nav>
  )
}
